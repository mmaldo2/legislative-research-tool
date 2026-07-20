from __future__ import annotations

import json
import subprocess
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.u8b_gate2_execution import (
    HARD_CAP_USD,
    Gate2SpendLedger,
    _assert_no_untracked_runtime_code,
    _parse_source_snapshot,
    _source_snapshot_rows,
    authenticate_gate1,
    build_execution_schedule,
    build_pairwise_coverage_rows,
    build_tokenizer_binding,
    load_frozen_candidates,
    load_tool_snapshot,
)
from lab.qualification.u8b_gate2_runtime import Gate2FrozenToolDispatcher

REPO = Path(__file__).resolve().parents[2]


def test_gate1_chain_and_frozen_schedule_authenticate() -> None:
    evidence = authenticate_gate1(REPO)
    assert evidence.implementation_commit_sha.startswith("11a959a")
    assert evidence.authority_commit_sha.startswith("9a9e966")
    assert evidence.freeze_commit_sha.startswith("2896bdc")
    assert evidence.freeze_archive_sha256 == (
        "124346c93bb893dee78442d8dd5cbaf753e3b50227c3efadcc0206e1da06ed9b"
    )
    assert evidence.source_snapshot_sha256 == (
        "1ad70ce85c0b80b2c8e2b694a58915a2663d02f9604ab4bd7468c79b1b807e04"
    )

    candidates = load_frozen_candidates(REPO, evidence)
    schedule = build_execution_schedule(candidates)
    assert len(schedule) == 162
    assert [item.schedule_position for item in schedule] == list(range(162))
    assert len({item.candidate_id for item in schedule}) == 162
    assert Counter(item.generating_policy for item in schedule) == {
        "claude-sonnet-4-6": 128,
        "r4sft0-ep2": 34,
    }
    assert Counter(item.stratum for item in schedule) == {
        "covoting_answerable": 6,
        "covoting_crossbody_empty": 74,
        "pairwise2_answerable": 38,
        "pairwise2_refusal": 10,
        "party_at_vote_control": 20,
        "party_at_vote_switcher": 11,
        "party_at_vote_refusal": 3,
    }
    coverage = build_pairwise_coverage_rows(REPO, candidates, evidence)
    assert len(coverage) == 38
    assert {row.candidate_id for row in coverage} == {
        item.candidate_id for item in candidates if item.stratum == "pairwise2_answerable"
    }


def test_frozen_source_snapshot_hash_is_enforced() -> None:
    with zipfile.ZipFile(
        REPO / "lab/qualification/portable/u8b_topup_identity_freeze_v2.zip"
    ) as archive:
        payload = archive.read("source_snapshot.jsonl")
    with pytest.raises(ValueError, match="source snapshot differs"):
        _parse_source_snapshot(payload, expected_sha256="0" * 64)


def test_spend_ledger_reserves_before_dispatch_and_never_crosses_cap() -> None:
    ledger = Gate2SpendLedger(hard_cap_usd=HARD_CAP_USD)
    first = ledger.reserve(
        local_call_id="episode-0",
        maximum_cost_usd=Decimal("0.40"),
    )
    assert ledger.worst_case_usd == Decimal("0.40")
    ledger.commit(first, actual_cost_usd=Decimal("0.17"))
    assert ledger.actual_known_usd == Decimal("0.17")
    assert ledger.worst_case_usd == Decimal("0.17")

    second = ledger.reserve(
        local_call_id="episode-1",
        maximum_cost_usd=HARD_CAP_USD - Decimal("0.17"),
    )
    assert ledger.worst_case_usd == HARD_CAP_USD
    with pytest.raises(ValueError, match="hard cap"):
        ledger.reserve(local_call_id="episode-2", maximum_cost_usd=Decimal("0.00000001"))
    ledger.mark_unknown(second)
    assert ledger.worst_case_usd == HARD_CAP_USD


def test_spend_ledger_rejects_duplicate_or_unreserved_dispositions() -> None:
    ledger = Gate2SpendLedger(hard_cap_usd=HARD_CAP_USD)
    reservation = ledger.reserve(
        local_call_id="episode-0",
        maximum_cost_usd=Decimal("1.00"),
    )
    with pytest.raises(ValueError, match="duplicate"):
        ledger.reserve(local_call_id="episode-0", maximum_cost_usd=Decimal("1.00"))
    ledger.commit(reservation, actual_cost_usd=Decimal("0.50"))
    with pytest.raises(ValueError, match="absent or already resolved"):
        ledger.commit(reservation, actual_cost_usd=Decimal("0.50"))


def test_spend_ledger_preserves_reservation_after_invalid_commit() -> None:
    ledger = Gate2SpendLedger(hard_cap_usd=HARD_CAP_USD)
    reservation = ledger.reserve(
        local_call_id="episode-0",
        maximum_cost_usd=Decimal("1.00"),
    )
    with pytest.raises(ValueError, match="exceeds"):
        ledger.commit(reservation, actual_cost_usd=Decimal("1.01"))
    assert ledger.worst_case_usd == Decimal("1.00")
    ledger.mark_unknown(reservation)
    assert ledger.unknown_reserved_usd == Decimal("1.00")


def test_paid_guard_rejects_untracked_runtime_code_but_allows_data(tmp_path) -> None:
    subprocess.run(
        ["git", "init", str(tmp_path)],
        check=True,
        capture_output=True,
    )
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")
    _assert_no_untracked_runtime_code(tmp_path)
    (tmp_path / "sitecustomize.py").write_text("raise SystemExit", encoding="utf-8")
    with pytest.raises(RuntimeError, match="untracked runtime code"):
        _assert_no_untracked_runtime_code(tmp_path)


def test_paid_guard_rejects_ignored_root_runtime_injection(tmp_path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / ".gitignore").write_text("sitecustomize.py\n", encoding="utf-8")
    (tmp_path / "sitecustomize.py").write_text("raise SystemExit", encoding="utf-8")
    with pytest.raises(RuntimeError, match="sitecustomize.py"):
        _assert_no_untracked_runtime_code(tmp_path)


def test_tokenizer_binding_is_exact_local_snapshot() -> None:
    first = build_tokenizer_binding()
    second = build_tokenizer_binding()
    assert first == second
    assert first.cached_snapshot_revision == "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a"
    assert first.stop_sequences == (248046,)


def test_execution_authority_write_stops_before_build_when_budget_is_infeasible(
    monkeypatch,
) -> None:
    import lab.qualification.u8b_gate2_execution as execution

    built: list[bool] = []
    monkeypatch.setattr(
        execution,
        "build_execution_authority",
        lambda *_args: built.append(True),
    )
    with pytest.raises(RuntimeError, match="historical successful rows"):
        execution.write_execution_authority(REPO)
    assert built == []


def test_committed_tool_snapshot_builds_complete_offline_dispatcher() -> None:
    evidence = authenticate_gate1(REPO)
    source = _source_snapshot_rows(REPO, evidence)
    event_rows, payload = load_tool_snapshot(REPO, evidence)
    assert len(event_rows) == 13_848
    assert sum(len(row["records"]) for row in event_rows) == 5_399_568

    dispatcher = Gate2FrozenToolDispatcher(source, event_rows)
    event_id = event_rows[0]["vote_event_id"]
    result = json.loads(dispatcher.dispatch("get_vote_event", {"vote_event_id": event_id}))
    assert result["vote_event_id"] == event_id
    assert len(result["records"]) == len(event_rows[0]["records"])

    senate_vote = next(
        row
        for row in source
        if row.get("source_type") == "bill_linked_118_vote" and row.get("chamber") == "senate"
    )
    senate_person = next(
        row
        for row in source
        if row.get("source_type") == "person" and row.get("person_id") == senate_vote["person_id"]
    )
    people = json.loads(
        dispatcher.dispatch(
            "find_people",
            {"name": senate_person["name"], "congress": "118", "chamber": "senate"},
        )
    )
    assert senate_vote["person_id"] in {row["person_id"] for row in people["people"]}
    positions = json.loads(
        dispatcher.dispatch(
            "get_member_vote_positions",
            {
                "person_id": senate_vote["person_id"],
                "congress": "118",
                "chamber": "senate",
            },
        )
    )
    assert positions["count"] > 0

    historical = json.loads(
        dispatcher.dispatch("get_vote_event", {"vote_event_id": "us-house-110-2007-0079"})
    )
    assert historical["vote_event_id"] == "us-house-110-2007-0079"
    assert historical["records"]
