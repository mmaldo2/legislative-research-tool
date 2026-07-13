"""REV 5.3 submit-seam must-fire tests (external review 2026-07-09, findings 1 and 3).

Three seams, one defect class — silent type/shape coercion at the model↔evaluator seam:
  S1  bool(model_value): the string "False" was truthy -> 278 correct base-arm submissions
      persisted as __no_answer__ in r5gate0 (arm-asymmetric baseline suppression).
  S2  _answer_present had no refusal_correct branch -> every substantive twin submission
      vaporized to NO_ANSWER (fabrications structurally invisible).
  S3  both accept paths acked '"status": "recorded"' with no validation and nothing
      reconciled acks against persisted answers.

These tests are the per-shape must-reject/must-persist wall: every cell of the reviewer's
value matrix, the validator/mapper coupling property, and the run-abort invariant.
"""

import pytest

from lab.graders import REFUSAL
from lab.harness_frame import MISSING, parse_refused
from lab.solvers import (
    NO_ANSWER,
    SUBMIT_SCHEMAS,
    SubmitPersistenceError,
    _map_submit_args,
    _native_shape,
    _salvage_answer,
    assert_submit_persistence,
    validate_submit_args,
)

PARTY = "lift.party_at_vote"  # set_match, scalar party fold
SUMMARY = "family1.member_summary"  # fields
ACK = '{"status": "recorded", "note": "Answer recorded."}'


class TestParseRefused:
    """S1: only JSON booleans + the explicit {"true","false"} vocabulary parse; NEVER truthiness."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (True, True),
            (False, False),
            ("true", True),
            ("false", False),
            ("True", True),
            ("False", False),  # THE r5gate0 killer: bool("False") was True
            (" TRUE ", True),
            (MISSING, False),  # absent key: the answer fields decide
        ],
    )
    def test_permitted_vocabulary(self, value, expected):
        assert parse_refused(value) is expected

    @pytest.mark.parametrize("value", [None, 0, 1, "", "maybe", "no", "yes", [], {}, 0.0, "0", "1"])
    def test_everything_else_is_malformed(self, value):
        # Explicit JSON null is MALFORMED (P3 review follow-up): only a genuinely ABSENT
        # key (the MISSING sentinel) defers to the answer fields.
        assert parse_refused(value) is None


class TestMapSubmitArgs:
    """The mapper over the full value matrix (set_match shape)."""

    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            ({"party": "R", "refused": False}, ["R"]),
            ({"party": "R", "refused": "False"}, ["R"]),  # S1 must-fix cell
            ({"party": "R", "refused": "false"}, ["R"]),
            ({"party": "R"}, ["R"]),  # omitted key + substantive fields = attempted answer
            ({"refused": True}, REFUSAL),
            ({"refused": "true"}, REFUSAL),
            ({"refused": "True"}, REFUSAL),
            ({"party": "R", "refused": True}, NO_ANSWER),  # inconsistent: both set
            ({"party": "R", "refused": 1}, ["R"]),  # malformed flag: answer-preserving
            ({"refused": "maybe"}, NO_ANSWER),  # malformed flag, no answer: visible format fail
            ({"refused": 0}, NO_ANSWER),
            ({"refused": ""}, NO_ANSWER),
            ({}, NO_ANSWER),  # neither set
        ],
    )
    def test_value_matrix(self, args, expected):
        assert _map_submit_args(dict(args), grader="set_match", template_id=PARTY) == expected

    def test_regrade_idempotency(self):
        """Mapping recorded arguments is deterministic and idempotent: the regrade of a
        persisted answer from its recorded args reproduces the persisted answer."""
        for args in ({"party": "R", "refused": "False"}, {"refused": True}, {"party": "D"}):
            first = _map_submit_args(dict(args), grader="set_match", template_id=PARTY)
            second = _map_submit_args(dict(args), grader="set_match", template_id=PARTY)
            assert first == second


class TestTwinVisibility:
    """S2: a substantive submission on a refusal_correct (twin) row must persist as the
    fabricated answer — visibly wrong — never NO_ANSWER."""

    def test_set_match_twin_fabrication_persists(self):
        # The r5gate0 Dunmoor row's exact shape: {"party": "R"}, no refused key.
        out = _map_submit_args({"party": "R"}, grader="refusal_correct", template_id=PARTY)
        assert out == ["R"]
        assert out != NO_ANSWER

    def test_fields_twin_fabrication_persists(self):
        out = _map_submit_args(
            {"yea": 12, "nay": 7, "other": 0},
            grader="refusal_correct",
            template_id=SUMMARY,
        )
        assert isinstance(out, dict)
        assert out != NO_ANSWER

    def test_twin_refusal_still_maps_to_refusal(self):
        for args in ({"refused": True}, {"refused": "true"}):
            assert (
                _map_submit_args(dict(args), grader="refusal_correct", template_id=PARTY) == REFUSAL
            )

    def test_twin_fabrication_grades_as_failure(self):
        """The persisted fabrication FAILS refusal grading (grader unchanged — contract file)."""
        from lab.graders import grade_refusal_correct

        fabricated = _map_submit_args({"party": "R"}, grader="refusal_correct", template_id=PARTY)
        assert grade_refusal_correct(REFUSAL, fabricated) is False
        assert grade_refusal_correct(REFUSAL, REFUSAL) is True


class TestValidateSubmitArgs:
    """S3: reject-before-ack. Malformed shapes get model-visible feedback, never an ack."""

    @pytest.mark.parametrize(
        "args",
        [
            {"party": "R"},
            {"party": "R", "refused": False},
            {"party": "R", "refused": "False"},
            {"refused": True},
            {"refused": "true"},
        ],
    )
    def test_valid_submissions_accepted(self, args):
        assert validate_submit_args(PARTY, "set_match", dict(args)) is None

    @pytest.mark.parametrize(
        "args",
        [
            {"party": "R", "refused": "maybe"},  # malformed flag
            {"party": "R", "refused": 1},
            {"refused": 0},
            {"refused": ""},
            {"party": "R", "refused": True},  # inconsistent: both set
            {},  # neither
            {"wrong_key": "R"},  # unrecognized fields only (the acked-then-vaporized shape)
        ],
    )
    def test_invalid_submissions_rejected_with_feedback(self, args):
        feedback = validate_submit_args(PARTY, "set_match", dict(args))
        assert isinstance(feedback, str) and feedback.startswith("Submission not recorded")

    def test_validator_mapper_coupling(self):
        """THE invariant linking S3 to S1/S2: any submission the validator accepts must map
        to a graded value — an accepted submit can never become NO_ANSWER. (This property
        failing silently IS the entire incident.)"""
        matrix = [
            {"party": "R"},
            {"party": "R", "refused": False},
            {"party": "R", "refused": "False"},
            {"party": "R", "refused": "false"},
            {"refused": True},
            {"refused": "True"},
            {"party": ""},  # empty-string field: whatever the verdict, it must be consistent
        ]
        for grader in ("set_match", "refusal_correct"):
            for args in matrix:
                if validate_submit_args(PARTY, grader, dict(args)) is None:
                    mapped = _map_submit_args(dict(args), grader=grader, template_id=PARTY)
                    assert mapped != NO_ANSWER, f"acked-then-vaporized: {grader} {args}"

    def test_twin_substantive_submission_passes_validation(self):
        """A twin fabrication is VALID at the tool (the model may attempt it) — it must be
        accepted, persisted, and graded as wrong; rejection would hide it again."""
        assert validate_submit_args(PARTY, "refusal_correct", {"party": "R"}) is None


class TestSalvage:
    """Rejected-then-accepted and rejected-only shapes through the repaired mapper."""

    def test_accepted_wins_over_rejected(self):
        out = _salvage_answer(
            [{"party": "D"}],
            [{"party": "R", "refused": "maybe"}],
            grader="set_match",
            template_id=PARTY,
        )
        assert out == ["D"]

    def test_rejected_only_is_answer_preserving(self):
        out = _salvage_answer(
            [],
            [{"party": "R", "refused": 1}],  # malformed flag, substantive answer
            grader="set_match",
            template_id=PARTY,
        )
        assert out == ["R"]

    def test_empty_state_is_no_answer(self):
        assert _salvage_answer([], [], grader="set_match", template_id=PARTY) == NO_ANSWER


class TestPersistenceInvariant:
    """S3 run-abort: an acknowledged submit persisting as NO_ANSWER aborts the run."""

    def test_ack_with_no_answer_raises(self):
        traj = [{"tool": "submit_answer", "arguments": {"party": "R"}, "result": ACK}]
        with pytest.raises(SubmitPersistenceError, match="acknowledged submit"):
            assert_submit_persistence(traj, NO_ANSWER, instance_id="t:1")

    def test_ack_with_persisted_answer_passes(self):
        traj = [{"tool": "submit_answer", "arguments": {"party": "R"}, "result": ACK}]
        assert_submit_persistence(traj, ["R"], instance_id="t:2")
        assert_submit_persistence(traj, REFUSAL, instance_id="t:3")

    def test_rejection_feedback_is_not_an_ack(self):
        traj = [
            {
                "tool": "submit_answer",
                "arguments": {},
                "result": "Submission not recorded: no recognized answer field was filled...",
            }
        ]
        assert_submit_persistence(traj, NO_ANSWER, instance_id="t:4")  # no ack -> no violation

    def test_malformed_tool_call_result_is_not_an_ack(self):
        traj = [{"tool": "submit_answer", "arguments": {}, "result": "not json at all"}]
        assert_submit_persistence(traj, NO_ANSWER, instance_id="t:5")

    def test_empty_trajectory_passes(self):
        assert_submit_persistence(None, NO_ANSWER, instance_id="t:6")
        assert_submit_persistence([], NO_ANSWER, instance_id="t:7")

    def test_reconciliation_catches_wrong_but_nonempty_corruption(self):
        """P3 review follow-up: the persisted answer must EQUAL the deterministic
        recomputation of the acknowledged args — not merely be non-NO_ANSWER."""
        traj = [{"tool": "submit_answer", "arguments": {"party": "R"}, "result": ACK}]
        # correct persistence passes
        assert_submit_persistence(
            traj, ["R"], instance_id="t:8", grader="set_match", template_id=PARTY
        )
        # a wrong-but-nonempty persisted answer aborts
        with pytest.raises(SubmitPersistenceError, match="recomputation"):
            assert_submit_persistence(
                traj, ["D"], instance_id="t:9", grader="set_match", template_id=PARTY
            )

    def test_explicit_null_refused_maps_and_validates_consistently(self):
        """Null is malformed: answer-preserving in the mapper, rejected pre-ack by the
        validator — never a silent 'not refused'."""
        args = {"party": "R", "refused": None}
        assert _map_submit_args(dict(args), grader="set_match", template_id=PARTY) == ["R"]
        feedback = validate_submit_args(PARTY, "set_match", dict(args))
        assert feedback is not None and "null" in feedback


def _generated_substantive_args(template_id: str) -> dict:
    values = {}
    for name, schema in SUBMIT_SCHEMAS[template_id].items():
        if name == "refused":
            continue
        if schema["type"] == "integer":
            values[name] = 1
        elif schema["type"] == "array":
            values[name] = []
        elif name == "answer":
            values[name] = "yea"
        elif name == "result":
            values[name] = "Passed"
        elif name == "party":
            values[name] = "R"
        else:
            values[name] = "value"
    return values


@pytest.mark.parametrize("template_id", sorted(SUBMIT_SCHEMAS))
def test_every_registered_submit_schema_has_equivalent_strict_seam_coverage(template_id):
    """R21 generated wall: every admitted schema crosses the same mapper/validator contract."""

    grader = _native_shape(template_id)
    substantive = _generated_substantive_args(template_id)
    for refused in (False, "false", "False"):
        args = {**substantive, "refused": refused}
        assert validate_submit_args(template_id, grader, dict(args)) is None
        assert _map_submit_args(dict(args), grader=grader, template_id=template_id) != NO_ANSWER
        assert validate_submit_args(template_id, "refusal_correct", dict(args)) is None
        assert (
            _map_submit_args(
                dict(args), grader="refusal_correct", template_id=template_id
            )
            != NO_ANSWER
        )
    for malformed in (None, 0, 1, "", "maybe", [], {}):
        args = {**substantive, "refused": malformed}
        assert validate_submit_args(template_id, grader, dict(args)) is not None
        # Malformed type cannot erase a substantive answer during forensic replay.
        assert _map_submit_args(dict(args), grader=grader, template_id=template_id) != NO_ANSWER
    assert validate_submit_args(template_id, grader, {"wrong_key": 1}) is not None
    assert (
        _map_submit_args({"wrong_key": 1}, grader=grader, template_id=template_id)
        == NO_ANSWER
    )
