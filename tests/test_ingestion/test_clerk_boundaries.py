"""Recorded-party precedence (round-5 D7): the pure boundary rule + override application.
Hermetic — no network/DB. The Kiley and Sablan cases from the gold-integrity finding are
pinned as the rule's canonical shapes."""

from datetime import date

import pytest

from src.ingestion.clerk_boundaries import (
    CONSISTENT,
    NON_MONOTONE,
    RECORDED_AFTER_YAML,
    RECORDED_BEFORE_YAML,
    derive_corrected_boundary,
)
from src.ingestion.congress_legislators import (
    PartySpan,
    _apply_boundary_overrides,
    _assert_disjoint,
)

D = date


class TestDeriveCorrectedBoundary:
    def test_kiley_shape_old_party_recorded_after_yaml_flip(self):
        """R->I announced 2026-03-09; the Clerk still records R on 03-17 -> the boundary is
        pushed to the day AFTER the last R evidence (that vote day stays R, half-open)."""
        v = derive_corrected_boundary(
            D(2026, 3, 9), "R", "I",
            [(D(2026, 2, 20), "R"), (D(2026, 3, 17), "R")],
        )
        assert v.rule == RECORDED_AFTER_YAML
        assert v.corrected == D(2026, 3, 18)

    def test_sablan_shape_new_party_recorded_before_yaml_flip(self):
        """I->D YAML boundary 2009-02-23; the Clerk records D from his FIRST vote 01-15 ->
        the boundary moves back to the earliest D evidence."""
        v = derive_corrected_boundary(
            D(2009, 2, 23), "I", "D",
            [(D(2009, 1, 15), "D"), (D(2009, 2, 1), "D"), (D(2009, 3, 10), "D")],
        )
        assert v.rule == RECORDED_BEFORE_YAML
        assert v.corrected == D(2009, 1, 15)

    def test_consistent_evidence_keeps_yaml_date(self):
        v = derive_corrected_boundary(
            D(2020, 6, 10), "R", "I",
            [(D(2020, 6, 1), "R"), (D(2020, 6, 15), "I")],
        )
        assert v.rule == CONSISTENT and v.corrected is None

    def test_no_evidence_keeps_yaml_date(self):
        v = derive_corrected_boundary(D(2020, 6, 10), "R", "I", [])
        assert v.rule == CONSISTENT and v.corrected is None
        assert v.n_old_evidence == 0 and v.n_new_evidence == 0

    def test_new_party_evidence_after_yaml_is_not_a_contradiction(self):
        """First new-party vote AFTER the YAML date cannot distinguish the boundary -> stands."""
        v = derive_corrected_boundary(D(2020, 6, 10), "R", "I", [(D(2020, 7, 1), "I")])
        assert v.rule == CONSISTENT and v.corrected is None

    def test_non_monotone_surfaces_with_no_override(self):
        v = derive_corrected_boundary(
            D(2020, 6, 10), "R", "I",
            [(D(2020, 6, 1), "I"), (D(2020, 6, 20), "R")],  # I then back to R
        )
        assert v.rule == NON_MONOTONE and v.corrected is None

    def test_same_day_old_and_new_is_non_monotone(self):
        v = derive_corrected_boundary(
            D(2020, 6, 10), "R", "I",
            [(D(2020, 6, 1), "R"), (D(2020, 6, 1), "I")],
        )
        assert v.rule == NON_MONOTONE

    def test_third_party_recording_is_non_monotone(self):
        v = derive_corrected_boundary(D(2020, 6, 10), "R", "I", [(D(2020, 6, 1), "D")])
        assert v.rule == NON_MONOTONE and v.corrected is None


class TestApplyBoundaryOverrides:
    def _kiley_spans(self):
        # Kevin Kiley's real bioguide is K000401 (the sweep's live override corrected his
        # boundary to 2026-03-19); this synthetic shape uses his span GEOMETRY.
        return [
            PartySpan("R", D(2023, 1, 3), D(2025, 1, 3)),
            PartySpan("R", D(2025, 1, 3), D(2026, 3, 9)),
            PartySpan("I", D(2026, 3, 9), D(2027, 1, 4)),
        ]

    def test_boundary_shift_moves_both_edges_and_stays_disjoint(self):
        anomalies: list = []
        out = _apply_boundary_overrides(
            "K000401", self._kiley_spans(), {("K000401", "2026-03-09"): "2026-03-18"}, anomalies
        )
        assert anomalies == []
        _assert_disjoint("K000401", out)
        assert out[1] == PartySpan("R", D(2025, 1, 3), D(2026, 3, 18))
        assert out[2] == PartySpan("I", D(2026, 3, 18), D(2027, 1, 4))

    def test_backward_shift_can_empty_the_earlier_span(self):
        """Sablan: I [01-06..02-23) corrected to D-from-01-06 -> the I span vanishes."""
        spans = [
            PartySpan("I", D(2009, 1, 6), D(2009, 2, 23)),
            PartySpan("D", D(2009, 2, 23), D(2011, 1, 3)),
        ]
        anomalies: list = []
        out = _apply_boundary_overrides(
            "S001177", spans, {("S001177", "2009-02-23"): "2009-01-06"}, anomalies
        )
        assert anomalies == []
        assert out == [PartySpan("D", D(2009, 1, 6), D(2011, 1, 3))]

    def test_out_of_range_override_is_an_anomaly_not_applied(self):
        spans = self._kiley_spans()
        anomalies: list = []
        out = _apply_boundary_overrides(
            "K000401", spans, {("K000401", "2026-03-09"): "2028-01-01"}, anomalies
        )
        assert out == spans
        assert len(anomalies) == 1 and "outside" in anomalies[0][1]

    def test_no_overrides_is_identity(self):
        spans = self._kiley_spans()
        assert _apply_boundary_overrides("K000401", spans, {}, []) is spans

    def test_unrelated_member_untouched(self):
        spans = self._kiley_spans()
        out = _apply_boundary_overrides(
            "OTHER", spans, {("K000401", "2026-03-09"): "2026-03-18"}, []
        )
        assert out == spans


class TestCastParties:
    HOUSE = """<?xml version="1.0"?>
<rollcall-vote><vote-metadata><congress>119</congress><rollcall-num>88</rollcall-num>
<action-date>17-Mar-2026</action-date></vote-metadata>
<vote-data>
<recorded-vote><legislator name-id="K000389" party="R" state="CA">Kiley</legislator>
<vote>Yea</vote></recorded-vote>
<recorded-vote><legislator name-id="A000001">NoParty</legislator><vote>Nay</vote></recorded-vote>
</vote-data></rollcall-vote>"""

    SENATE = """<?xml version="1.0"?>
<roll_call_vote><congress>118</congress><session>2</session><vote_number>339</vote_number>
<vote_date>December 21, 2024,  09:00 AM</vote_date>
<members>
<member><lis_member_id>S354</lis_member_id><party>D</party><vote_cast>Yea</vote_cast></member>
<member><lis_member_id>S001</lis_member_id><vote_cast>Nay</vote_cast></member>
</members></roll_call_vote>"""

    def test_house_party_attribute_captured(self):
        from src.ingestion.vote_parsers import parse_house_roll_xml

        v = parse_house_roll_xml(self.HOUSE)
        assert v.cast_parties == {"K000389": "R"}  # absent attribute -> absent key
        assert ("A000001", "Nay") in v.casts  # casts shape untouched

    def test_senate_party_element_captured(self):
        from src.ingestion.vote_parsers import parse_senate_vote_xml

        v = parse_senate_vote_xml(self.SENATE)
        assert v.cast_parties == {"S354": "D"}
        assert ("S001", "Nay") in v.casts


class TestOverridesLoader:
    def test_missing_file_is_empty(self, tmp_path):
        from src.ingestion.congress_legislators import load_boundary_overrides

        assert load_boundary_overrides(tmp_path / "nope.json") == {}

    def test_roundtrip(self, tmp_path):
        import json

        from src.ingestion.congress_legislators import load_boundary_overrides

        p = tmp_path / "b.json"
        p.write_text(json.dumps({"overrides": [
            {"person_id": "K000389", "yaml_boundary": "2026-03-09", "corrected": "2026-03-18"}
        ]}))
        assert load_boundary_overrides(p) == {("K000389", "2026-03-09"): "2026-03-18"}


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
