"""Hermetic tests for the paired lift analysis (no DB, no SDK, no network).

Two layers:
  - the stat primitives, pinned to PUBLISHED / hand-verifiable oracles (the asymmetric Newcombe case
    catches a phi-sign error; the McNemar values are exact-binomial closed forms);
  - the trace-reading pipeline on a synthetic JSONL fixture: pairing, hash-homogeneity, the
    conditional-vs-ITT split, the post-exclusion tie rule, pairwise cost exclusion, and the pinned
    report-JSON shape.
"""

import json

import pytest

from lab.experiments import lift_analysis as la
from lab.manifest import RunManifest


@pytest.fixture(autouse=True)
def _unit_test_admission_bypass(monkeypatch):
    from lab.qualification import admission

    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: None)


# --- stat primitives --------------------------------------------------------------------------
def test_mcnemar_exact_oracles():
    assert la.mcnemar_exact(4, 0)[0] == pytest.approx(0.125)  # 2*C(4,0)*0.5^4
    assert la.mcnemar_exact(8, 0)[0] == pytest.approx(2 / 256)  # 2*0.5^8
    assert la.mcnemar_exact(3, 3)[0] == 1.0  # symmetric -> clips to 1
    p, note = la.mcnemar_exact(0, 0)
    assert p == 1.0 and "degenerate" in note  # the ceiling case is flagged, not fabricated


def test_mcnemar_power_wall():
    # cannot reach p<0.05 until b+c >= 6 (2*0.5^6 = 0.03125) -- documents the small-N limit
    assert la.mcnemar_exact(5, 0)[0] > 0.05
    assert la.mcnemar_exact(6, 0)[0] < 0.05


def test_wilson_oracles():
    assert la.wilson(0, 0) == (0.0, 1.0)  # no information
    lo, hi = la.wilson(1, 1)  # ceiling p_hat=1 -> NON-zero width (Wald would give width 0)
    assert hi == 1.0 and 0.0 < lo < 1.0
    lo, hi = la.wilson(5, 10)
    assert lo < 0.5 < hi  # symmetric around 0.5


def test_newcombe_published_example():
    # Newcombe (1998) method 10, the worked example: a=10,b=4,c=1,d=5 -> ~[-0.056, +0.336].
    # The asymmetry (theta=0.15, phi~0.5) makes this discriminate a sign error in the correction.
    lo, hi = la.newcombe_paired(10, 4, 1, 5)
    assert lo == pytest.approx(-0.056, abs=0.004)
    assert hi == pytest.approx(0.336, abs=0.004)


def test_newcombe_properties():
    # symmetric table (b==c) -> theta=0 -> CI symmetric about 0
    lo, hi = la.newcombe_paired(5, 3, 3, 5)
    assert lo == pytest.approx(-hi, abs=1e-9)
    # boundary (a=0 -> a margin's factor zero -> phi=0 path) must not crash + stays in [-1,1]
    lo, hi = la.newcombe_paired(0, 4, 0, 6)
    assert -1.0 <= lo <= hi <= 1.0
    # fully degenerate
    assert la.newcombe_paired(0, 0, 0, 0) == (-1.0, 1.0)
    # both arms perfect (a=n) -> theta 0, still a valid (non-NaN) interval
    lo, hi = la.newcombe_paired(10, 0, 0, 0)
    assert lo <= 0.0 <= hi


def test_boot_ratio_deterministic_and_guards():
    # A clearly cheaper than B -> ratio B/A > 1; same seed -> identical CI (reproducible)
    cost_a = [0.10, 0.12, 0.11, 0.09]
    cost_b = [0.40, 0.42, 0.38, 0.41]
    r1 = la.boot_ratio_ci(cost_b, cost_a, n_boot=2000, seed=7)
    r2 = la.boot_ratio_ci(cost_b, cost_a, n_boot=2000, seed=7)
    assert r1 == r2 and r1[2] > 2.0  # median ratio ~ 0.40/0.105 ~ 3.8
    assert la.boot_ratio_ci([], [], n_boot=10) is None  # empty -> None
    assert la.boot_ratio_ci([0.0, 0.0], [1.0, 1.0], n_boot=50)[2] == 0.0  # mean(A)=0 ok (num)


# --- instance aggregation (the tie rule + conditional/ITT) ------------------------------------
def _rep(subtype="success", correct=1.0):
    return {"result_subtype": subtype, "verdict": {"subscores": {"answer_correct": correct}}}


def test_instance_outcome_tie_and_exclusion():
    # NB (Round 3): non-success reps here carry answer_correct=None — faithful to PRE-round-3
    # data, where an exhaustion row was NO_ANSWER by construction. A non-success rep WITH a graded
    # answer is the round-3 SALVAGED shape and now counts by its grade (graded_correct; covered in
    # test_round3_analysis.py) — that combination could not exist in older traces.
    # 3 success reps, 2 correct -> majority correct
    o = la.instance_outcome([_rep(), _rep(), _rep(correct=0.0)])
    assert o["cond_correct"] is True and o["itt_correct"] is True and o["flipped"] is True
    # 2 success reps split 1-1 (post-exclusion tie) -> INCORRECT (conservative rule)
    o = la.instance_outcome([_rep(), _rep(correct=0.0)])
    assert o["cond_correct"] is False
    # no success rep -> outside the conditional population, ITT scores wrong
    o = la.instance_outcome([_rep("error_max_turns", correct=None), _rep(None, correct=None)])
    assert o["cond_correct"] is None and o["itt_correct"] is False and o["n_succ"] == 0
    # a truncation among reps lowers ITT but not conditional (1 of 2 success, that one correct)
    o = la.instance_outcome([_rep(), _rep("error_max_turns", correct=None)])
    assert o["cond_correct"] is True and o["itt_correct"] is False  # 1/2 not a majority of total


def test_build_2x2_conditional_drops_unanswered():
    out_a = {
        "i1": {"cond_correct": True, "itt_correct": True},
        "i2": {"cond_correct": None, "itt_correct": False},
    }
    out_b = {
        "i1": {"cond_correct": False, "itt_correct": False},
        "i2": {"cond_correct": True, "itt_correct": True},
    }
    # conditional: i2 dropped (A is None) -> only i1: A+ B- -> b=1
    assert la.build_2x2(out_a, out_b, key="cond_correct") == (0, 1, 0, 0)
    # ITT: both kept -> i1 A+B- (b), i2 A-B+ (c)
    assert la.build_2x2(out_a, out_b, key="itt_correct") == (0, 1, 1, 0)


def test_rollout_cost_real_then_proxy():
    row = {"cost": 0.5, "policy": {"model": "claude-haiku-4-5"}}
    assert la.rollout_cost(row) == (0.5, "real")
    row = {
        "cost": None,
        "input_tokens": 1000,
        "output_tokens": 100,
        "policy": {"model": "claude-haiku-4-5"},
    }
    c, src = la.rollout_cost(row)
    assert src == "proxy" and c == pytest.approx(1000 * 1e-6 + 100 * 5e-6)
    row = {"cost": None, "input_tokens": None, "output_tokens": None, "policy": {"model": "x"}}
    assert la.rollout_cost(row) == (None, "missing")


def test_cost_vectors_pairwise_exclusion():
    reps_a = {
        "i1": [{"cost": 0.1, "policy": {"model": "m"}}],
        "i2": [{"cost": 0.2, "policy": {"model": "m"}}],
    }
    reps_b = {
        "i1": [{"cost": 0.3, "policy": {"model": "m"}}],
        "i2": [
            {"cost": None, "input_tokens": None, "output_tokens": None, "policy": {"model": "m"}}
        ],
    }  # i2 missing in B -> dropped from BOTH
    ca, cb, cov = la.cost_vectors(reps_a, reps_b)
    assert ca == [0.1] and cb == [0.3] and cov == 0.5


# --- end-to-end pipeline over a synthetic JSONL fixture ---------------------------------------
def _trace_row(
    iid,
    model,
    surface,
    *,
    subtype="success",
    ac=1.0,
    dc=1.0,
    fv=1.0,
    cost=0.1,
    refusal=False,
    ch="C1",
    coh="CT1",
    raw="",
):
    return {
        "trace_schema_version": "v1",
        "instance_id": iid,
        "template_id": "lift.t",
        "tier": "C",
        "params": {},
        "prompt": "p",
        "gold": {},
        "grader": "fields",
        "is_refusal": refusal,
        "refusal_reason": None,
        "policy": {"name": "agent", "backend": "agent-sdk", "surface": surface, "model": model},
        "solver_kind": "agent",
        "answer": {},
        "trajectory": [],
        "raw": raw,
        "verdict": {
            "passed": True,
            "score": 1.0,
            "feedback": "",
            "subscores": {
                "format_valid": fv,
                "decision_correct": dc,
                "answer_correct": ac,
                "grounded": None,
            },
        },
        "seed": 42,
        "engine": "postgres",
        "grading_contract_hash": ch,
        "content_hash": coh,
        "dataset_fingerprint": {"vote_events": 1},
        "latency_ms": 1.0,
        "input_tokens": None,
        "output_tokens": None,
        "cost": cost,
        "result_subtype": subtype,
    }


def _write_run(tmp_path, run_id, files):
    names = []
    for fname, rows in files:
        (tmp_path / fname).write_text("".join(json.dumps(r) + "\n" for r in rows))
        names.append(fname)
    RunManifest(
        run_id=run_id,
        params={},
        rollout_seed=42,
        grading_contract_hash="C1",
        content_hash="CT1",
        dataset_fingerprint={"vote_events": 1},
        cell_files=names,
    ).save(tmp_path)


def test_analyze_end_to_end(tmp_path):
    mdl = "claude-haiku-4-5"
    # ours: both instances correct & cheap; web: i1 correct (pricey), i2 TRUNCATED (non-success)
    ours = [
        _trace_row("lift.t:1", mdl, "ours", cost=0.1),
        _trace_row("lift.t:2", mdl, "ours", cost=0.1),
    ]
    web = [
        _trace_row("lift.t:1", mdl, "web", cost=0.5),
        _trace_row("lift.t:2", mdl, "web", subtype="error_max_turns", ac=0.0, cost=0.5),
    ]
    _write_run(
        tmp_path,
        "t0",
        [("ablation_t0_haiku_ours_all_x.jsonl", ours), ("ablation_t0_haiku_web_all_x.jsonl", web)],
    )
    rep = la.analyze("t0", runs_dir=tmp_path, n_boot=500, bootstrap_seed=1)

    t = rep["templates"]["lift.t"]
    # web completion 1/2 (i2 truncated); ours 2/2
    assert t["arms"][f"{mdl}|web"]["completion"] == 0.5
    assert t["arms"][f"{mdl}|ours"]["completion"] == 1.0
    cmp = next(c for c in t["comparisons"] if c["kind"] == "lift_SH_vs_ST")
    # conditional: only i1 paired (web i2 unanswered) -> both correct -> a=1
    assert cmp["conditional"]["table_abcd"] == [1, 0, 0, 0]
    # ITT: i1 both correct (a), i2 ours-correct web-wrong (b) -> [1,1,0,0]
    assert cmp["itt"]["table_abcd"] == [1, 1, 0, 0]
    # cost ratio web/ours ~ 0.5/0.1 = 5x (>1 => ours cheaper); coverage 100% (both arms have cost)
    assert cmp["cost_ratio_B_over_A"]["per_instance_median"] == pytest.approx(5.0)
    assert cmp["cost_ratio_B_over_A"]["pairwise_coverage"] == 1.0
    # the artifact is written + self-describing
    written = json.loads((tmp_path / "lift_analysis_t0.json").read_text())
    assert written["grading_contract_hash"] == "C1" and written["bootstrap_seed"] == 1


def test_analyze_report_json_keys_pinned(tmp_path):
    """The analysis JSON IS the pre-reg result record -- pin its top-level shape so a refactor can't
    silently reshape the published artifact."""
    mdl = "claude-haiku-4-5"
    _write_run(
        tmp_path,
        "t1",
        [
            ("ablation_t1_haiku_ours_all_x.jsonl", [_trace_row("lift.t:1", mdl, "ours")]),
            ("ablation_t1_haiku_web_all_x.jsonl", [_trace_row("lift.t:1", mdl, "web")]),
        ],
    )
    rep = la.analyze("t1", runs_dir=tmp_path, n_boot=100)
    assert set(rep) == {
        "run_id",
        "prereg_doc_sha",
        "grading_contract_hash",
        "content_hash",
        "dataset_fingerprint",
        "rollout_seed",
        "bootstrap_seed",
        "delta",
        "templates",
        "analysis_only",
        "claim_eligible",
    }


def test_load_run_rejects_mixed_hashes(tmp_path):
    mdl = "claude-haiku-4-5"
    _write_run(
        tmp_path,
        "bad",
        [
            ("ablation_bad_a.jsonl", [_trace_row("lift.t:1", mdl, "ours", coh="CT1")]),
            (
                "ablation_bad_b.jsonl",
                [_trace_row("lift.t:2", mdl, "ours", coh="CT2")],
            ),  # different!
        ],
    )
    with pytest.raises(RuntimeError, match="signatures"):
        la.load_run("bad", runs_dir=tmp_path)


def test_load_run_missing_manifest(tmp_path):
    with pytest.raises(FileNotFoundError, match="no manifest"):
        la.load_run("nope", runs_dir=tmp_path)


def test_load_run_rejects_unclassified_agent_errors(tmp_path):
    mdl = "claude-sonnet-4-6"
    _write_run(
        tmp_path,
        "unknown",
        [
            (
                "ablation_unknown_a.jsonl",
                [
                    _trace_row(
                        "lift.t:1",
                        mdl,
                        "ours",
                        subtype="agent_error_unclassified",
                    )
                ],
            )
        ],
    )
    with pytest.raises(RuntimeError, match="UNCLASSIFIED AGENT ERROR"):
        la.load_run("unknown", runs_dir=tmp_path)


def test_load_run_rejects_foreign_model_drift(tmp_path):
    """A genuine served-model swap (e.g. a freshly-released Sonnet 5 aliased in) must HARD-ERROR the
    analysis, never be silently averaged into the pre-registered comparison."""
    mdl = "claude-sonnet-4-6"
    marker = "<MODEL_DRIFT requested=claude-sonnet-4-6 served=['claude-sonnet-5-20260601']>"
    _write_run(
        tmp_path,
        "drift",
        [
            ("ablation_drift_a.jsonl", [_trace_row("lift.t:1", mdl, "ours")]),
            (
                "ablation_drift_b.jsonl",
                [_trace_row("lift.t:2", mdl, "ours", subtype="model_drift", raw=marker)],
            ),
        ],
    )
    with pytest.raises(RuntimeError, match="FOREIGN model"):
        la.load_run("drift", runs_dir=tmp_path)


def test_load_run_unparseable_drift_fails_closed(tmp_path):
    """A `model_drift` row whose marker can't be parsed is treated as REAL drift (fail closed) --
    the benign reclassification must never be reachable without a verified served set."""
    mdl = "claude-sonnet-4-6"
    _write_run(
        tmp_path,
        "drift",
        [("ablation_drift_a.jsonl", [_trace_row("lift.t:1", mdl, "ours", subtype="model_drift")])],
    )
    with pytest.raises(RuntimeError, match="MODEL-DRIFT|FOREIGN"):
        la.load_run("drift", runs_dir=tmp_path)


def test_load_run_tolerates_benign_drift_and_restores_subtype(tmp_path):
    """The guard MIS-FIRES on an SDK `<synthetic>` sentinel and on the pinned alias's dated snapshot
    -- there the pinned model DID serve the (correctly graded) rollout, so the row is restored to
    its true subtype and analyzed, not blocked."""
    mdl = "claude-sonnet-4-6"
    synthetic = (
        "<MODEL_DRIFT requested=claude-sonnet-4-6 served=['<synthetic>', 'claude-sonnet-4-6']>"
    )
    snapshot = "<MODEL_DRIFT requested=claude-sonnet-4-6 served=['claude-sonnet-4-6-20250930']>"
    _write_run(
        tmp_path,
        "benign",
        [
            (
                "ablation_benign_a.jsonl",
                [_trace_row("lift.t:1", mdl, "ours", subtype="model_drift", raw=synthetic)],
            ),
            (
                "ablation_benign_b.jsonl",
                [_trace_row("lift.t:2", mdl, "ours", subtype="model_drift", raw=snapshot)],
            ),
        ],
    )
    rows, _ = la.load_run("benign", runs_dir=tmp_path)  # does NOT raise
    # both benign drifts restored to `success` (they completed with a passing verdict)
    assert [r["result_subtype"] for r in rows] == ["success", "success"]
    assert all(la._rep_correct(r) for r in rows)


def test_refusal_rows_excluded_from_pairing(tmp_path):
    mdl = "claude-haiku-4-5"
    rows = [
        _trace_row("lift.t:1", mdl, "ours"),
        _trace_row("lift.t:refusal:NX", mdl, "ours", refusal=True),
    ]
    cells = la.pair_by_instance(rows)
    # the refusal twin is filtered; only the answerable instance is in the cell
    assert set(cells[("lift.t", mdl, "ours", None, None)]) == {"lift.t:1"}


def test_infra_rollouts_dropped_entirely():
    """An apparatus failure (sandbox/SDK/credit) is dropped ENTIRELY -- not counted against
    completion -- unlike a `timeout`, a legitimate non-completion the agent owns."""
    mdl = "claude-sonnet-4-6"
    rows = [
        _trace_row("lift.t:1", mdl, "web", subtype="success", ac=1.0),
        _trace_row("lift.t:2", mdl, "web", subtype="agent_infra", ac=0.0),  # credit/SDK -> dropped
        _trace_row("lift.t:3", mdl, "web", subtype="sandbox_infra", ac=0.0),  # sandbox -> dropped
        _trace_row("lift.t:4", mdl, "web", subtype="timeout", ac=0.0),  # KEPT (non-completion)
    ]
    cell = la.pair_by_instance(rows)[("lift.t", mdl, "web", None, None)]
    assert set(cell) == {"lift.t:1", "lift.t:4"}  # the two infra rollouts are gone
    summ = la.arm_summary(cell)
    # completion = 1 success / 2 kept rollouts (timeout counts against it; infra does not)
    assert summ["rollouts"] == 2 and summ["completion"] == 0.5


# --- Round 2R: dense per-criterion channel (analysis-side) -------------------------------------
def _fields_row(gold, answer, *, ac, grader="fields"):
    r = _trace_row("i-x", "m", "ours", ac=ac)
    r["gold"], r["answer"], r["grader"] = gold, answer, grader
    return r


def test_criteria_correct_encoding():
    gold = {"yea": 3, "nay": 2, "other": 1}
    # correct / wrong / omitted -> 1.0 / 0.0 / None (None checked BEFORE _match_field dispatch)
    crit = la.criteria_correct(_fields_row(gold, {"yea": 3, "nay": 9, "other": None}, ac=0.0))
    assert crit == {"yea": 1.0, "nay": 0.0, "other": None}
    # all-correct row
    assert la.criteria_correct(_fields_row(gold, dict(gold), ac=1.0)) == {
        "yea": 1.0,
        "nay": 1.0,
        "other": 1.0,
    }
    # whole-row None: non-fields grader, ineligible (answer_correct None), non-dict answer
    assert la.criteria_correct(_fields_row(5, 5, ac=1.0, grader="exact_int")) is None
    assert la.criteria_correct(_fields_row(gold, dict(gold), ac=None)) is None
    assert la.criteria_correct(_fields_row(gold, "not a dict", ac=0.0)) is None


def test_dense_sparse_consistency_property():
    """For coerced rows (key-set == gold's): all fields 1.0 <=> answer_correct == 1.0."""
    from lab.graders import grade

    gold = {"yea": 3, "nay": 2, "other": 1}
    for answer in (
        dict(gold),
        {**gold, "nay": 5},
        {**gold, "other": None},
        {"yea": 0, "nay": 0, "other": 0},
    ):
        verdict = grade("fields", gold, answer, is_refusal=False)
        row = _fields_row(gold, answer, ac=verdict.subscores["answer_correct"])
        crit = la.criteria_correct(row)
        assert (verdict.subscores["answer_correct"] == 1.0) == all(v == 1.0 for v in crit.values())


def test_pooled_criterion_rate_none_counts_against():
    gold = {"a": 1, "b": 2}
    rows = [
        _fields_row(gold, {"a": 1, "b": 2}, ac=1.0),  # 2/2
        _fields_row(gold, {"a": 1, "b": None}, ac=0.0),  # 1/2 -- omission counts against
        _fields_row(5, 5, ac=1.0, grader="exact_int"),  # not decomposable -> excluded
    ]
    rate, total = la.pooled_criterion_rate(rows)
    assert total == 4 and rate == pytest.approx(3 / 4)
    assert la.pooled_criterion_rate([]) == (None, 0)


# --- Round 2R: schema-version homogeneity + split leakage audit --------------------------------
def test_load_run_rejects_mixed_schema_versions(tmp_path):
    r1 = _trace_row("i1", "m", "ours")
    r2 = _trace_row("i2", "m", "ours")
    r2["trace_schema_version"] = "v2"
    _write_run(tmp_path, "rv", [("a.jsonl", [r1, r2])])
    with pytest.raises(RuntimeError, match="signatures"):
        la.load_run("rv", tmp_path)


def _split_row(iid, pid, tag, template="lift.member_summary_118house"):
    r = _trace_row(iid, "m", "ours")
    r["template_id"] = template
    r["params"] = {"person_id": pid, "congress": "118", "chamber": "house", "split": tag}
    return r


def test_audit_split_passes_clean_dev_and_skips_all(tmp_path):
    from lab.experiments.lift_instances import member_split_bucket

    dev_pid = next(f"p{i}" for i in range(100) if member_split_bucket(f"p{i}") == "dev")
    row = _split_row("i1", dev_pid, "dev")
    _write_run(tmp_path, "rs1", [("a.jsonl", [row])])
    m = RunManifest.load("rs1", tmp_path)
    m.params = {"split_resolved": {"lift.member_summary_118house": "dev"}}
    la.audit_split([row], m)  # clean: no raise
    m.params = {"split": "all"}
    la.audit_split([_split_row("i2", "anything", None)], m)  # 'all': audits nothing


def test_audit_split_hard_fails_on_leakage(tmp_path):
    from lab.experiments.lift_instances import member_split_bucket

    holdout_pid = next(f"p{i}" for i in range(200) if member_split_bucket(f"p{i}") == "holdout")
    leaked = _split_row("i1", holdout_pid, "dev")  # generator tag LIES; audit re-derives
    m = RunManifest(run_id="rs2", params={"split": "dev"}, rollout_seed=42)
    with pytest.raises(RuntimeError, match="SPLIT LEAKAGE"):
        la.audit_split([leaked], m)
    # refusal twins are exempt
    twin = _split_row("i3", holdout_pid, None)
    twin["is_refusal"] = True
    la.audit_split([twin], m)


def test_qualified_analysis_forwards_complete_u6_authority(tmp_path, monkeypatch):
    """The production analysis seam must not call an obsolete/partial health API."""

    from types import SimpleNamespace

    from lab.qualification import admission, health
    from lab.qualification.canonical import canonical_json_bytes
    from tests.test_lab.test_qualification_health import (
        _protocol,
        _training_inventory,
    )
    from tests.test_lab.test_qualification_health import (
        _row as qualified_row,
    )

    row = qualified_row()
    protocol = _protocol(row)
    protocol_payload = canonical_json_bytes(protocol) + bytes((10,))
    inventory, inventory_ref = _training_inventory(row)
    inventory_name = health.authority_snapshot_name(inventory_ref)
    manifest = SimpleNamespace(
        run_id="u6test",
        expected_population_file="expected.json",
        first_row_event_file="event.json",
        cell_files=["cell.jsonl"],
        artifact_file_hashes=(
            ("event.json", "e" * 64),
            ("expected.json", "f" * 64),
            (inventory_name, inventory_ref.sha256),
        ),
    )
    payloads = {
        (tmp_path / "expected.json").resolve(): protocol_payload,
        (tmp_path / "event.json").resolve(): b"event" + bytes((10,)),
        (tmp_path / "cell.jsonl").resolve(): b"row" + bytes((10,)),
        (tmp_path / inventory_name).resolve(): inventory.canonical_bytes(),
    }
    decision = SimpleNamespace(request=SimpleNamespace())
    controller = object()
    monkeypatch.setattr(
        admission,
        "enforce_admission",
        lambda *_args, **_kwargs: decision,
    )
    monkeypatch.setattr(
        admission,
        "snapshot_manifest_artifacts",
        lambda *_args, **_kwargs: (manifest, payloads),
    )
    monkeypatch.setattr(la, "load_run", lambda *_args, **_kwargs: ([{}], manifest))

    class HealthCalledError(RuntimeError):
        pass

    def capture(**kwargs):
        assert kwargs["manifest"] is manifest
        assert kwargs["training_exposure_inventory_bytes"] == inventory.canonical_bytes()
        assert kwargs["training_corpus_manifest_payloads"] == {}
        assert kwargs["semantic_ledger_payloads"] == {}
        assert kwargs["training_corpus_payloads"] == {}
        assert kwargs["admission_controller"] is controller
        assert kwargs["admission_decision"] is decision
        assert kwargs["file_payloads"] == {
            "cell.jsonl": b"row" + bytes((10,)),
            inventory_name: inventory.canonical_bytes(),
        }
        raise HealthCalledError

    monkeypatch.setattr(health, "audit_qualified_payloads", capture)
    with pytest.raises(HealthCalledError):
        la.analyze(
            "u6test",
            runs_dir=tmp_path,
            admission_controller=controller,
            admission_decision=decision,
            coverage_registry_paths=object(),
        )
