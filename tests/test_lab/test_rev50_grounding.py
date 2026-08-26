"""REV 5.0 bump acceptance (docs/plans/2026-07-07-rev5.0-round5-contract-bump.md §3):
the six set-shape golden fixtures, the new parsers' round-trips, and the ROUND-4 REPLAY
INVARIANCE regression — real round-4 rows re-grounded through the post-bump grounding.py must
reproduce their stored subscores exactly (the cross-bump comparability of the 0.05/1.000
round-4 baselines rests on this, plan D16). Hermetic."""

import json
from pathlib import Path

import pytest

from lab.grounding import ground_answer, grounded_for_row, records_from_trajectory

FX = Path(__file__).parent / "fixtures" / "grounding"

_COVOTING = "lift.covoting_118house"
_PARTY = "lift.party_at_vote"


def _positions_step(pid: str, rows: list[tuple[str, str]]) -> dict:
    """A genuine get_member_vote_positions result via the REAL encoder (encoder<->parser
    agreement by construction, the round-2R pattern)."""
    from src.api.chat import _encode_position_records

    return {
        "tool": "get_member_vote_positions",
        "arguments": {"person_id": pid, "congress": "118", "chamber": "house"},
        "result": _encode_position_records(pid, "118", "house", rows),
    }


def _event_step(eid: str, members: list[tuple[str, str, str]]) -> dict:
    return {
        "tool": "get_vote_event",
        "arguments": {"vote_event_id": eid},
        "result": json.dumps(
            {
                "vote_event_id": eid,
                "motion_text": "On Passage",
                "result": "Passed",
                "chamber": "house",
                "vote_date": "2019-06-01",
                "yes_count": 220,
                "no_count": 210,
                "other_count": 3,
                "records": [
                    {"person_id": p, "name": n, "option": o, "party": pt}
                    for p, n, o, pt in [(m[0], "Name", m[1], m[2]) for m in members]
                ],
            }
        ),
    }


_E = "us-house-118-2023-000"
_PARAMS = {"person_a": "A1", "person_b": "B1", "congress": "118", "chamber": "house"}
_TRAJ = [
    _positions_step("A1", [(_E + "1", "yea"), (_E + "2", "yea"), (_E + "3", "nay")]),
    _positions_step("B1", [(_E + "1", "nay"), (_E + "2", "yea"), (_E + "3", "present")]),
]
# disagreement set derived from the trajectory above: event 1 only (event 3: B present).
_RECORDS = records_from_trajectory(_TRAJ)


class TestSetShapeGoldens:
    """REV 5.0 §3: the six pinned cases."""

    def test_1_correct_set(self):
        assert ground_answer(_COVOTING, _PARAMS, [_E + "1"], _RECORDS) == 1.0

    def test_2_superset_claim(self):
        # claimed {1,2}, derived {1} -> Jaccard 1/2
        assert ground_answer(_COVOTING, _PARAMS, [_E + "1", _E + "2"], _RECORDS) == 0.5

    def test_3_subset_claim(self):
        # derived {1,3}: make B1's e3 a nay so both 1 and 3 disagree... use a wider trajectory
        traj = [
            _positions_step("A1", [(_E + "1", "yea"), (_E + "3", "nay")]),
            _positions_step("B1", [(_E + "1", "nay"), (_E + "3", "yea")]),
        ]
        recs = records_from_trajectory(traj)
        assert ground_answer(_COVOTING, _PARAMS, [_E + "1"], recs) == 0.5  # claimed ⊂ derived

    def test_4_empty_vs_empty(self):
        # both retrieved, zero disagreements -> derived == claimed == empty -> 1.0
        traj = [
            _positions_step("A1", [(_E + "1", "yea")]),
            _positions_step("B1", [(_E + "1", "yea")]),
        ]
        assert ground_answer(_COVOTING, _PARAMS, [], records_from_trajectory(traj)) == 1.0

    def test_5_disjoint_wrong(self):
        assert ground_answer(_COVOTING, _PARAMS, [_E + "9"], _RECORDS) == 0.0

    def test_6_singleton_party(self):
        params = {"person_id": "S1", "vote_event_id": _E + "7"}
        recs = records_from_trajectory([_event_step(_E + "7", [("S1", "yea", "R")])])
        assert ground_answer(_PARTY, params, ["R"], recs) == 1.0
        assert ground_answer(_PARTY, params, "R", recs) == 1.0  # scalar claim, grader parity
        assert ground_answer(_PARTY, params, ["D"], recs) == 0.0


class TestSetShapeNones:
    def test_missing_partner_scope_is_none_never_verified_empty(self):
        """The lazy-empty exploit stays closed: one member's records alone reconcile NOTHING
        (crossbody twins ground to None BY DESIGN, REV 5.0 §2)."""
        traj = [_positions_step("A1", [(_E + "1", "yea")])]
        assert ground_answer(_COVOTING, _PARAMS, [], records_from_trajectory(traj)) is None

    def test_no_party_evidence_is_none(self):
        params = {"person_id": "S1", "vote_event_id": _E + "7"}
        assert ground_answer(_PARTY, params, ["R"], []) is None

    def test_dict_answer_on_set_template_is_none(self):
        assert ground_answer(_COVOTING, _PARAMS, {"vote_event_ids": []}, _RECORDS) is None


class TestNewParsers:
    def test_positions_roundtrip_through_allowlist(self):
        recs = records_from_trajectory([_positions_step("A1", [(_E + "1", "yea")])])
        assert recs == [
            {
                "vote_event_id": _E + "1",
                "person_id": "A1",
                "congress": "118",
                "chamber": "house",
                "option": "yea",
            }
        ]

    def test_event_parser_carries_asof_party(self):
        (rec,) = records_from_trajectory([_event_step(_E + "7", [("S1", "yea", "R")])])
        assert rec["party"] == "R" and rec["person_id"] == "S1"
        assert rec["congress"] is None  # window-tolerant: the event payload names no congress

    def test_pairwise2_legacy_records_cannot_gain_u5_full_grounding(self):
        answer = {"agreements": 1, "shared_events": 2}
        assert ground_answer("lift.pairwise2_118house", _PARAMS, answer, _RECORDS) is None


class TestRound4ReplayInvariance:
    """Plan D16: the bump is purely additive — REAL round-4 rows (r4gate0/r4cal1: grounded
    1.0, fractional, and None cases, both families) re-grounded through the post-bump code
    reproduce the STORED subscores exactly."""

    def test_replay_reproduces_stored_grounded(self):
        fixture = FX / "round4_replay_rows.jsonl"
        rows = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]
        assert len(rows) >= 12, "replay fixture too thin to certify the bump"
        stored = [((r.get("verdict") or {}).get("subscores") or {}).get("grounded") for r in rows]
        assert 1.0 in stored and None in stored  # the mix the regression needs
        assert any(isinstance(g, float) and 0 < g < 1 for g in stored)
        for row, want in zip(rows, stored, strict=True):
            assert grounded_for_row(row) == want, row["instance_id"]


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
