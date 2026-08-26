from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.qualification import u8b_topup_selection as parent
from lab.qualification import u8b_topup_selection_successor as successor
from lab.qualification.canonical import canonical_json_bytes, validate_canonical_bytes
from lab.qualification.u8b_selection_algorithm import SelectionCandidate

REPO = Path(__file__).resolve().parents[2]


def _candidate(candidate_id: str, stratum: str) -> SelectionCandidate:
    return SelectionCandidate(
        candidate_id=candidate_id,
        stratum=stratum,
        template_id="lift.party_at_vote",
        params={"person_id": "P000001", "vote_event_id": "event"},
        prompt=f"prompt {candidate_id}",
        gold=["D"],
        grader="set_match",
        is_refusal=False,
        refusal_reason=None,
        supervised_target_member_ids=("P000001",),
        semantic_entity_tuple=("lift.party_at_vote", "answerable", "P000001", "event"),
        determining_evidence_sha256="1" * 64,
    )


def test_failure_record_is_canonical_aggregate_only_and_parent_outputs_absent() -> None:
    path = REPO / successor.FAILURE_PATH
    record = validate_canonical_bytes(path.read_bytes(), successor.ParentFailureRecord)

    assert path.read_bytes() == canonical_json_bytes(record)
    assert record.status == "FAILED/NO_OUTPUT/NO_EXTERNAL_CALLS"
    assert record.identities_published is False
    assert record.identities_retained is False
    assert record.provider_calls == record.model_calls == record.training_calls == 0
    assert not (REPO / successor.PARENT_FREEZE_PATH).exists()
    assert not (REPO / successor.PARENT_ARCHIVE_PATH).exists()


def test_missing_event_namespaces_are_disjoint() -> None:
    assert successor.MISSING_EVENT_START < successor.MISSING_EVENT_STOP
    assert successor.MISSING_EVENT_STOP <= successor.R6_MISSING_EVENT_START


def test_committed_successor_authority_is_canonical_and_postdates_implementation() -> None:
    path = REPO / successor.AUTHORITY_PATH
    if not path.exists():
        pytest.skip("successor authority is created only after the implementation commit")
    record = validate_canonical_bytes(path.read_bytes(), successor.SuccessorAuthority)

    assert path.read_bytes() == canonical_json_bytes(record)
    assert record == successor.build_authority(REPO)
    assert record.identities_materialized is False
    assert record.observed_successor_support_counts_recorded is False
    assert record.provider_calls == record.model_calls == record.training_calls == 0
    assert successor._authority_commit(REPO, record)


class _PartyCursor:
    def __init__(self) -> None:
        self.rows: list[tuple[str]] = []

    def execute(self, query: str, _params=None) -> None:
        assert "SELECT id FROM vote_events" in query
        self.rows = []

    def fetchall(self):
        return self.rows


class _PartyConnection:
    def __init__(self) -> None:
        self.cur = _PartyCursor()

    def cursor(self) -> _PartyCursor:
        return self.cur


def test_party_refusal_universe_covers_every_train_member_once(monkeypatch) -> None:
    members = ["P000003", "P000001", "P000002"]
    monkeypatch.setattr(successor, "_house_member_ids", lambda _conn: members)
    monkeypatch.setattr(successor, "_split_universe", lambda values, _split: values)
    monkeypatch.setattr(successor, "_apply_train_split", lambda values, _split: values)
    monkeypatch.setattr(
        successor, "_names", lambda _cur, values: {value: f"Member {value}" for value in values}
    )
    monkeypatch.setattr(successor, "_train_split_fields", lambda _pid: {"train_split": "train"})

    candidates = successor._complete_party_refusal_universe(_PartyConnection(), "0" * 64)

    assert len(candidates) == len(members)
    assert [item.params["person_id"] for item in candidates] == sorted(members)
    assert [item.params["vote_event_id"] for item in candidates] == [
        "us-house-118-2024-7000",
        "us-house-118-2024-7001",
        "us-house-118-2024-7002",
    ]
    assert all(item.is_refusal for item in candidates)
    assert all(item.supervised_target_member_ids for item in candidates)
    assert all(item.params["train_split"] == "train" for item in candidates)


class _CrossbodyCursor:
    def __init__(self) -> None:
        self.rows = []

    def execute(self, query: str, _params=None) -> None:
        if "COUNT(*) AS nvotes" in query:
            self.rows = [
                ("P000001", "D", "house", "House One", 500),
                ("P000002", "R", "house", "House Two", 500),
                ("P000003", "D", "senate", "Senate One", 300),
                ("P000004", "R", "senate", "Senate Two", 300),
            ]
        else:
            assert "SELECT DISTINCT vr.person_id" in query
            self.rows = []

    def fetchall(self):
        return self.rows


class _CrossbodyConnection:
    def __init__(self) -> None:
        self.cur = _CrossbodyCursor()

    def cursor(self) -> _CrossbodyCursor:
        return self.cur


def test_crossbody_universe_is_complete_cartesian_product(monkeypatch) -> None:
    monkeypatch.setattr(successor, "_split_universe", lambda values, _split: values)
    monkeypatch.setattr(successor, "_apply_train_split", lambda values, _split: values)
    monkeypatch.setattr(
        successor,
        "_pair_tags",
        lambda _a, _b: {"split": "dev", "train_split": "train"},
    )

    candidates = successor._complete_crossbody_universe(_CrossbodyConnection(), "0" * 64)

    pairs = {(item.params["person_a"], item.params["person_b"]) for item in candidates}
    assert pairs == {
        ("P000001", "P000003"),
        ("P000001", "P000004"),
        ("P000002", "P000003"),
        ("P000002", "P000004"),
    }
    assert all(item.gold == [] for item in candidates)
    assert all(not item.is_refusal for item in candidates)
    assert all(len(item.supervised_target_member_ids) == 2 for item in candidates)


def test_successor_support_replaces_only_failed_strata(monkeypatch) -> None:
    retained = _candidate("retained", "covoting_answerable")
    dropped_crossbody = _candidate("old-crossbody", "covoting_crossbody_empty")
    dropped_party = _candidate("old-party", "party_at_vote_refusal")
    new_crossbody = _candidate("new-crossbody", "covoting_crossbody_empty")
    new_party = _candidate("new-party", "party_at_vote_refusal")
    monkeypatch.setattr(
        parent,
        "_support",
        lambda _conn, _sha: [retained, dropped_crossbody, dropped_party],
    )
    monkeypatch.setattr(
        successor, "_complete_crossbody_universe", lambda _conn, _sha: [new_crossbody]
    )
    monkeypatch.setattr(
        successor, "_complete_party_refusal_universe", lambda _conn, _sha: [new_party]
    )

    result = successor._support(SimpleNamespace(), "0" * 64)

    assert {item.candidate_id for item in result} == {"retained", "new-crossbody", "new-party"}


def test_successor_one_shot_builder_refuses_overwrite_before_materialization(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "freeze.json").write_text("occupied", encoding="utf-8")
    monkeypatch.setattr(successor, "FREEZE_PATH", "freeze.json")
    monkeypatch.setattr(successor, "ARCHIVE_PATH", "freeze.zip")
    monkeypatch.setattr(
        successor,
        "_materialize",
        lambda _repo: pytest.fail("materialization must not run after overwrite refusal"),
    )

    with pytest.raises(ValueError, match="one-shot build refuses overwrite"):
        successor.build_freeze(tmp_path)
