"""Round-5 widened families (plan D6/D13): pair-aware split tags, solver-map registration for
the three new lift templates, and the exporter's mixed-pair exclusion tally. Hermetic except the
requires_pg live-shape checks."""

import pytest

from lab.experiments import lift_instances as lift
from lab.experiments.lift_instances import (
    _R6_TWIN_DESIGN,
    LIFT_TEMPLATES,
    TEMPLATE_LIFT_COVOTING,
    TEMPLATE_LIFT_PAIRWISE2,
    TEMPLATE_LIFT_PARTY,
    _ambiguous_display,
    _missing_r6_vote_events,
    _pair_tags,
    _r6_party_twin_members,
    _require_r6_twin_split,
    _verified_r6_ambiguous_queries,
    member_split_bucket,
)
from lab.experiments.train_split import member_train_bucket


def _find_pid(bucket: str, train: str | None = None, avoid: set | None = None) -> str:
    """Deterministically search synthetic pids until the salt hashes give the wanted buckets
    (the salts are fixed, so these searches are stable across runs)."""
    for i in range(10_000):
        pid = f"TESTPID{i:05d}"
        if avoid and pid in avoid:
            continue
        if member_split_bucket(pid) != bucket:
            continue
        if train is None or (bucket == "dev" and member_train_bucket(pid) == train):
            return pid
    raise AssertionError("no pid found — salts changed?")


class TestPairTags:
    def test_same_side_dev_pair_carries_single_tags(self):
        a = _find_pid("dev", "train")
        b = _find_pid("dev", "train", avoid={a})
        assert _pair_tags(a, b) == {"split": "dev", "train_split": "train"}

    def test_dev_holdout_pair_is_mixed_with_no_train_tag(self):
        tags = _pair_tags(_find_pid("dev"), _find_pid("holdout"))
        assert tags["split"] == "mixed"
        assert "train_split" not in tags  # the sub-split is defined only within dev

    def test_train_eval_straddle_tags_mixed(self):
        tags = _pair_tags(_find_pid("dev", "train"), _find_pid("dev", "eval"))
        assert tags == {"split": "dev", "train_split": "mixed"}

    def test_holdout_pair_has_no_train_tag(self):
        a = _find_pid("holdout")
        b = _find_pid("holdout", avoid={a})
        assert _pair_tags(a, b) == {"split": "holdout"}


class TestRound6TwinIntake:
    def test_display_preserves_query_tokens(self):
        assert _ambiguous_display("Joe") == "Rep. Joe"
        assert _ambiguous_display("Kevin CA") == "Rep. Kevin, CA"
        assert [
            token
            for token in _ambiguous_display("Kevin CA").lower().replace(",", " ").split()
            if token.isalpha()
        ] == ["kevin", "ca"]

    def test_design_is_certification_split_only(self):
        _require_r6_twin_split(_R6_TWIN_DESIGN, "dev", "eval")
        with pytest.raises(ValueError, match="certification-only"):
            _require_r6_twin_split(_R6_TWIN_DESIGN, "dev", "train")
        with pytest.raises(ValueError, match="unknown twin_design"):
            _require_r6_twin_split("invented", "dev", "eval")

    def test_ambiguity_and_missing_event_guards_must_fire(self):
        class Cursor:
            def __init__(self):
                self.rows = []

            def execute(self, query, _params):
                self.rows = [] if "vote_events WHERE" in query else [("G000595",), ("S000185",)]

            def fetchall(self):
                return self.rows

        class Connection:
            def __init__(self):
                self.cursor_value = Cursor()

            def cursor(self):
                return self.cursor_value

        conn = Connection()
        assert len(_verified_r6_ambiguous_queries(conn, 4, 4630)) == 4
        events = _missing_r6_vote_events(conn, 3, 4630)
        assert len(events) == 3 and len(set(events)) == 3
        assert all(event.startswith("us-house-118-2024-") for event in events)

    def test_party_twins_draw_from_full_eval_roster_not_answerable_strata(self, monkeypatch):
        roster = [f"P{i:02d}" for i in range(20)]
        monkeypatch.setattr(lift, "_house_member_ids", lambda _conn: roster)
        monkeypatch.setattr(lift, "_split_universe", lambda ids, _split: ids)
        monkeypatch.setattr(lift, "_apply_train_split", lambda ids, _split: ids)
        chosen = _r6_party_twin_members(object(), 15, 4630, "dev", "eval")
        assert len(chosen) == 15 and len(set(chosen)) == 15


def test_variant_solver_registration():
    """The three round-5 templates must resolve in every solver map their grader path reads
    (else _asolve_sdk / OpenModelSolver KeyErrors mid-run)."""
    from lab import solvers

    # pairwise2: the frozen pairwise ANSWER contract verbatim, the COMPACT tool surface.
    for table in (solvers.GOLD_KEYS, solvers.NUMERIC_FIELDS, solvers.SUBMIT_SCHEMAS):
        assert table[TEMPLATE_LIFT_PAIRWISE2] == table["family1.pairwise_agreement"]
    assert solvers.TEMPLATE_TOOLS[TEMPLATE_LIFT_PAIRWISE2] == [
        "find_people",
        "get_member_vote_positions",
    ]
    # covoting: frozen family6 set_match contract, compact tool.
    assert solvers.SET_MATCH_FIELD[TEMPLATE_LIFT_COVOTING] == "vote_event_ids"
    assert (
        solvers.SUBMIT_SCHEMAS[TEMPLATE_LIFT_COVOTING]
        == solvers.SUBMIT_SCHEMAS["family6.covoting_disagreement"]
    )
    assert solvers.TEMPLATE_TOOLS[TEMPLATE_LIFT_COVOTING] == [
        "find_people",
        "get_member_vote_positions",
    ]
    # party_at_vote: the frozen family9 surface verbatim (incl. the scalar party fold).
    assert solvers.SET_MATCH_FIELD[TEMPLATE_LIFT_PARTY] == "party"
    assert solvers.TEMPLATE_TOOLS[TEMPLATE_LIFT_PARTY] == ["get_vote_event"]
    assert (
        solvers.SET_MATCH_SCALAR_FOLD[TEMPLATE_LIFT_PARTY]
        is solvers.SET_MATCH_SCALAR_FOLD["family9.member_party_at_vote"]
    )
    # registry entries: split-aware, dev-by-default (E1 convention).
    for name in ("lift_pairwise2", "lift_covoting", "lift_party_at_vote"):
        t = LIFT_TEMPLATES[name]
        assert t.split_aware and t.default_split == "dev"


class TestExporterMixedPairExclusion:
    def _row(self, **params):
        return {
            "instance_id": "lift.t:1:a:b",
            "template_id": "lift.t",
            "is_refusal": False,
            "result_subtype": "success",
            "trajectory": [],
            "params": params,
            "gold": {"agreements": 3},
            "verdict": {
                "passed": True,
                "subscores": {"answer_correct": 1.0, "grounded": 1.0, "format_valid": 1.0},
            },
        }

    def test_mixed_train_split_excluded_and_tallied(self):
        from lab.experiments.sft_corpus import select_corpus_rows

        rows = [
            self._row(person_a="A", person_b="B", split="dev", train_split="mixed"),
            self._row(person_a="A", person_b="B", split="mixed"),
            self._row(person_a="A", person_b="B", split="dev", train_split="train"),
        ]
        selected, tallies, needles = select_corpus_rows(rows)
        assert tallies["mixed_pair"] == 2
        assert tallies["answerable_kept"] == 1
        assert len(selected) == 1  # only the clean-side row survives

    def test_single_member_rows_unaffected(self):
        """Round-4 corpora carry no 'mixed' tags — the new gate is a no-op on them (the round-4
        briefing re-export byte-identity precedent)."""
        from lab.experiments.sft_corpus import select_corpus_rows

        rows = [self._row(person_id="P000123", split="dev", train_split="train")]
        selected, tallies, _ = select_corpus_rows(rows)
        assert tallies["mixed_pair"] == 0 and len(selected) == 1


# --- requires_pg: live generator shapes ---------------------------------------------------------


def _conn():
    from lab.harness import get_connection

    try:
        return get_connection()
    except Exception as exc:  # noqa: BLE001 -- unreachable means skip, not fail
        pytest.skip(f"Postgres unreachable: {exc}")


@pytest.mark.requires_pg
def test_covoting_variant_live_shape():
    from lab.experiments.lift_instances import generate_lift_covoting
    from lab.precompute import Precomputed

    conn = _conn()
    insts = generate_lift_covoting(conn, 6, 4501, Precomputed(), split="dev", train_split="train")
    answerable = [i for i in insts if i.params.get("kind") == "answerable"]
    assert answerable, "no covoting pairs generated"
    for inst in answerable:
        assert inst.params["split"] == "dev" and inst.params["train_split"] == "train"
        for pid in (inst.params["person_a"], inst.params["person_b"]):
            assert member_split_bucket(pid) == "dev"
            assert member_train_bucket(pid) == "train"
        assert isinstance(inst.gold, set)
        for eid in inst.gold:
            assert eid not in inst.prompt  # no gold leak into the prompt
    crossbody = [i for i in insts if i.params.get("kind") == "crossbody_empty"]
    for inst in crossbody:
        assert inst.gold == set() and not inst.is_refusal
        assert member_split_bucket(inst.params["person_b"]) == "dev"  # the senator, same side
    refusals = [i for i in insts if i.is_refusal]
    assert refusals, "no fabricated-name refusal twins"


@pytest.mark.requires_pg
def test_pairwise2_variant_live_shape():
    from lab.experiments.lift_instances import generate_lift_pairwise2
    from lab.precompute import Precomputed

    conn = _conn()
    insts = generate_lift_pairwise2(conn, 5, 4502, Precomputed(), split="dev", train_split="eval")
    answerable = [i for i in insts if not i.is_refusal]
    assert answerable
    for inst in answerable:
        assert inst.params["split"] == "dev" and inst.params["train_split"] == "eval"
        assert set(inst.gold) == {"agreements", "shared_events"}
        assert inst.gold["agreements"] <= inst.gold["shared_events"]


@pytest.mark.requires_pg
def test_party_at_vote_variant_live_shape():
    from lab.experiments.lift_instances import generate_lift_party_at_vote
    from lab.precompute import Precomputed

    conn = _conn()
    insts = generate_lift_party_at_vote(conn, 4, 4503, Precomputed(), split="dev")
    answerable = [i for i in insts if not i.is_refusal]
    if not answerable:
        pytest.skip("no dev-side switchers in this DB")
    for inst in answerable:
        assert inst.params["kind"] in ("switcher", "control")
        assert inst.params["split"] == "dev"
        assert member_split_bucket(inst.params["person_id"]) == "dev"
        (party,) = inst.gold  # singleton set
        assert party in ("D", "R", "I", "L")
        assert inst.params["vote_event_id"] in inst.prompt
    twins = [i for i in insts if i.is_refusal]
    assert twins, "family9 variant must carry refusal twins (the frozen template lacks them)"
