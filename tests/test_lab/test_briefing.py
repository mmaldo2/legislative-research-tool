"""Round 2R Family A — lift.member_briefing5_118house.

Hermetic: the five predicates on hand-built row dicts (every Phase-0 edge: the 216-216 tie, the
veto-override exclusion, suspension variants, NULL motion, margin boundaries), the gold-path
STOP asserts, the recompute path over the GENUINE detailed fixture, and the registration
surfaces. requires_pg: gold==recompute correspondence on the fixture member + generator shape +
the fabricated-name absence guard."""

import json
from pathlib import Path

import pytest

from lab.grounding import (
    _recompute_briefing,
    assert_briefing_rows,
    briefing_fields,
    ground_answer,
    is_supermajority_question,
    is_suspension,
    records_from_trajectory,
)

FX = Path(__file__).parent / "fixtures" / "grounding"
BRIEFING = "lift.member_briefing5_118house"
PARAMS = {"person_id": "B001278", "congress": "118", "chamber": "house"}


def _row(option, result, yes, no, motion):
    return {
        "option": option,
        "result": result,
        "yes_count": yes,
        "no_count": no,
        "motion_text": motion,
    }


# --- predicates on Phase-0 edge rows ------------------------------------------------------------


def test_exclusion_predicates():
    assert is_suspension("On Motion to Suspend the Rules and Pass, as Amended")
    assert not is_suspension("On Passage")
    assert is_supermajority_question("On Motion to Suspend the Rules and Agree")
    assert is_supermajority_question(
        "Passage, Objections of the President To The Contrary Notwithstanding"
    )
    assert is_supermajority_question(None)  # NULL motion -> excluded (conservative)
    assert not is_supermajority_question("On Agreeing to the Amendment")
    assert not is_supermajority_question("On Motion to Recommit")


def test_briefing_fields_edge_rows():
    rows = [
        # tie fails (real 2023-311 shape): member voted nay WITH the winners; flipping the nay
        # -> 217-215 passes => pivotal AND a narrow win (margin 0)
        _row("nay", "Failed", 216, 216, "On Agreeing to the Amendment"),
        # passed by 1 (real 2023-221 shape): yea with winners -> pivotal + narrow win
        _row("yea", "Agreed to", 218, 217, "On Agreeing to the Amendment"),
        # passed by 3: yea flipped -> 216-214 still passes => narrow win (<=5) but NOT pivotal
        _row("yea", "Agreed to", 217, 214, "On Agreeing to the Amendment"),
        # VETO OVERRIDE (real 2023-149 shape): result Failed despite yes>no -- excluded from the
        # majority universe (no narrow/pivotal), but losing_side still counts the yea-on-failed
        _row(
            "yea",
            "Failed",
            219,
            200,
            "Passage, Objections of the President To The Contrary Notwithstanding",
        ),
        # suspension yea: counts suspension_yea; excluded from majority universe
        _row("yea", "Passed", 300, 100, "On Motion to Suspend the Rules and Pass"),
        # losing side, wide margin: no narrow/pivotal
        _row("nay", "Passed", 300, 100, "On Passage"),
        # present: not cast -- contributes to NOTHING
        _row("present", "Passed", 220, 210, "On Passage"),
    ]
    assert briefing_fields(rows) == {
        "votes_cast": 6,
        "losing_side": 2,  # veto-override yea-on-failed + the wide-margin nay-on-passed
        "suspension_yea": 1,
        "narrow_wins": 3,  # tie-nay, passed-by-1 yea, passed-by-3 yea
        "pivotal": 2,  # tie-nay, passed-by-1 yea
    }


def test_flip_asymmetry_losing_votes_never_flip():
    """A LOSING-side vote can never flip the outcome (flipping it only widens the winners'
    margin); only winners' votes flip, and the tie-fails rule makes the thresholds asymmetric
    (yea flips passed-by-<=2; nay flips failed-by-<=1 ONLY)."""
    rows = [
        _row("yea", "Failed", 210, 220, "On Passage"),  # losing yea: flip -> 209-221, no
        _row("nay", "Passed", 220, 210, "On Passage"),  # losing nay: flip -> 221-209, no
        _row("nay", "Failed", 215, 216, "On Passage"),  # winning nay, by 1: flip -> 216-215 YES
        _row("nay", "Failed", 214, 216, "On Passage"),  # winning nay, by 2: flip -> tie FAILS
    ]
    f = briefing_fields(rows)
    assert f["votes_cast"] == 4 and f["pivotal"] == 1 and f["losing_side"] == 2


def test_gold_asserts_stop_and_surface():
    with pytest.raises(ValueError, match="vocab drift"):
        assert_briefing_rows([_row("yea", "Passed, 2/3 Required", 300, 100, "On Passage")])
    with pytest.raises(ValueError, match="NULL tallies"):
        assert_briefing_rows([_row("yea", "Passed", None, 100, "On Passage")])
    with pytest.raises(ValueError, match="exclusion list is incomplete"):
        # a supermajority-shaped inconsistency NOT covered by the pattern list
        assert_briefing_rows([_row("yea", "Failed", 250, 180, "On Some Novel 2/3 Question")])
    # the veto override is covered by the list -> consistent
    assert_briefing_rows(
        [
            _row(
                "yea",
                "Failed",
                219,
                200,
                "Passage, Objections of the President To The Contrary Notwithstanding",
            )
        ]
    )


# --- recompute path -----------------------------------------------------------------------------


def _detailed_records():
    step = json.loads((FX / "real_detailed_result.json").read_text(encoding="utf-8"))
    return records_from_trajectory([step])


def test_briefing_recompute_over_real_fixture_grounds_to_one():
    records = _detailed_records()
    derived = _recompute_briefing(PARAMS, records)
    assert derived is not None and set(derived) == {
        "votes_cast",
        "losing_side",
        "suspension_yea",
        "narrow_wins",
        "pivotal",
    }
    assert derived["votes_cast"] > 1000  # full-attendance member
    assert 0 <= derived["pivotal"] <= 20  # Phase-0 census range
    assert ground_answer(BRIEFING, PARAMS, derived, records) == 1.0
    wrong = {**derived, "pivotal": derived["pivotal"] + 1, "losing_side": 0}
    assert ground_answer(BRIEFING, PARAMS, wrong, records) == pytest.approx(3 / 5)


def test_thin_only_retrieval_cannot_verify_briefing():
    """Partial-context verification would let four hallucinated fields hide behind one
    verifiable votes_cast -> thin-only scope is None, never a partial fraction."""
    thin = json.loads((FX / "real_thin_result.json").read_text(encoding="utf-8"))
    records = records_from_trajectory([thin])
    answer = {
        "votes_cast": 1204,
        "losing_side": 1,
        "suspension_yea": 2,
        "narrow_wins": 3,
        "pivotal": 4,
    }
    assert ground_answer(BRIEFING, PARAMS, answer, records) is None


def test_context_aware_dedupe_thin_never_evicts_detailed():
    thin = json.loads((FX / "real_thin_result.json").read_text(encoding="utf-8"))
    detailed = json.loads((FX / "real_detailed_result.json").read_text(encoding="utf-8"))
    # detailed first, thin second: the thin re-retrieval must not strip event context
    records = records_from_trajectory([detailed, thin])
    assert _recompute_briefing(PARAMS, records) == _recompute_briefing(
        PARAMS, records_from_trajectory([detailed])
    )


# --- registration surfaces ----------------------------------------------------------------------


def test_briefing_registered_in_all_solver_maps_and_all_int():
    from lab import solvers

    keys = solvers.GOLD_KEYS[BRIEFING]
    assert keys == ("votes_cast", "losing_side", "suspension_yea", "narrow_wins", "pivotal")
    # P8 trap: all-int template => NUMERIC_FIELDS must cover every gold key
    assert solvers.NUMERIC_FIELDS[BRIEFING] == keys
    assert set(solvers.SUBMIT_SCHEMAS[BRIEFING]) == set(keys) | {"refused"}
    assert solvers.TEMPLATE_TOOLS[BRIEFING] == [
        "find_people",
        "get_member_voting_record_detailed",
    ]


def test_fabricated_names_deterministic():
    from lab.experiments.lift_instances import _fabricated_names

    assert _fabricated_names(42, 3) == _fabricated_names(42, 3)
    assert len(set(_fabricated_names(42, 6))) == 6  # no dupes within a twin set


# --- requires_pg: gold==recompute correspondence + generator shape ------------------------------


def _conn():
    from lab.harness import get_connection

    try:
        return get_connection()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Postgres unreachable: {exc}")


@pytest.mark.requires_pg
def test_gold_equals_recompute_on_fixture_member():
    """THE correspondence test: gold (base-rowset SQL + predicates) == recompute (the captured
    detailed-tool payload + THE SAME predicates) for the same member. Divergence means the tool's
    universe and the gold universe have drifted apart -- the identity the design guarantees."""
    from lab.experiments.lift_instances import _briefing_gold

    conn = _conn()
    try:
        gold = _briefing_gold(conn.cursor(), "B001278")
    finally:
        conn.close()
    assert gold == _recompute_briefing(PARAMS, _detailed_records())


@pytest.mark.requires_pg
def test_briefing_generator_shape_dev_default_and_named_twins():
    from lab.experiments.lift_instances import (
        TEMPLATE_LIFT_BRIEFING,
        generate_lift_briefing,
        member_split_bucket,
    )
    from lab.precompute import Precomputed

    conn = _conn()
    try:
        insts = generate_lift_briefing(conn, 6, 42, Precomputed())  # split defaults to DEV
        answerable = [i for i in insts if not i.is_refusal]
        twins = [i for i in insts if i.is_refusal]
        assert len(answerable) == 6 and twins
        for i in answerable:
            assert i.template_id == TEMPLATE_LIFT_BRIEFING and i.grader == "fields"
            assert set(i.gold) == {
                "votes_cast",
                "losing_side",
                "suspension_yea",
                "narrow_wins",
                "pivotal",
            }
            assert i.params["split"] == "dev"
            assert member_split_bucket(i.params["person_id"]) == "dev"
            assert i.params["person_id"] not in i.prompt  # no internal-id leak
            assert "Suspend the Rules" in i.prompt and "tie fails" in i.prompt  # pinned defs
        for t in twins:
            assert t.grader == "refusal_correct" and "split" not in t.params
            assert "NX-" not in t.prompt  # twins are NAMED, never internal-id phrased
    finally:
        conn.close()
