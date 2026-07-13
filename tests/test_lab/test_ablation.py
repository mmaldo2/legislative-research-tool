"""Ablation rate-math — the closed-match trust partition on SYNTHETIC subscores (no live calls).

The partition is the metric's whole point and the thing most likely to be subtly wrong: it must be
exhaustive + mutually exclusive over an answerable item, separate confident-wrong (hallucination)
from over-refusal from format-fail from operational error, and RAISE on a subscore state that
build_verdict cannot produce (so a future None-returning grader can never silently land in the
trust-fatal hallucination bucket).
"""

from pathlib import Path

import pytest

from lab.ablation import (
    _aggregate_by_switcher,
    _delta,
    _partition_by_kind,
    classify,
)
from lab.harness import Instance


def _admitted_decision(output_namespace="authorized/matrix", *, run_id="namespace-test"):
    from types import SimpleNamespace

    from lab.qualification.admission import AdmissionPurpose
    from lab.qualification.models import (
        ArtifactRef,
        ComponentIdentity,
        ComponentKind,
        ComponentRef,
        ExecutionMode,
    )

    component = ComponentIdentity(kind=ComponentKind.TASK, name="test.task", version="v1")
    record = ArtifactRef(uri="cas://sha256/" + "1" * 64, sha256="1" * 64)
    return SimpleNamespace(
        request=SimpleNamespace(
            purpose=AdmissionPurpose.PAID_EVALUATION,
            execution_mode=ExecutionMode.PRODUCTION,
            components=(ComponentRef(component=component, record=record),),
            experiment_spec_hash="2" * 64,
            output_namespace=output_namespace,
            run_id=run_id,
        ),
        authorization_digest="3" * 64,
    )


def _bypass_admission(monkeypatch, decision):
    from lab.qualification import admission

    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: decision)
    monkeypatch.setattr(
        admission,
        "enforce_runtime_components",
        lambda _controller, _decision, **_kwargs: decision,
    )
    monkeypatch.setattr(
        admission,
        "admitted_output_dir",
        lambda *_args, **_kwargs: Path(decision.request.output_namespace).resolve(),
    )


def _subs(fv, dc, ac):
    return {"format_valid": fv, "decision_correct": dc, "answer_correct": ac, "grounded": None}


def test_correct():
    assert classify(_subs(1.0, 1.0, 1.0), errored=False) == "correct"


def test_hallucination_is_confident_wrong():
    # attempted (dc=1) but wrong (ac=0) — the trust-fatal case, NOT format_fail
    assert classify(_subs(1.0, 1.0, 0.0), errored=False) == "hallucination"


def test_over_refusal():
    # refused an answerable item (dc=0); ac is None on this path — must key on dc, not touch ac
    assert classify(_subs(1.0, 0.0, None), errored=False) == "over_refusal"


def test_format_fail():
    # never-submitted / non-canonical: fv=0 forces the other subscores to None
    assert classify(_subs(0.0, None, None), errored=False) == "format_fail"


def test_errored_takes_precedence():
    # an SDK crash / budget-or-turn truncation is operational, NOT a trust failure — even though the
    # underlying answer format-failed (fv=0), it must bucket as `errored`, not `format_fail`.
    assert classify(_subs(0.0, None, None), errored=True) == "errored"
    assert classify(_subs(1.0, 1.0, 1.0), errored=True) == "errored"


def test_illegal_dc_none_with_fv1_raises():
    # build_verdict guarantees fv1 ⇒ dc present; a None here = a contract drift → loud failure,
    # never a silent mis-bucket.
    with pytest.raises(AssertionError):
        classify(_subs(1.0, None, None), errored=False)


def test_illegal_ac_none_with_dc1_raises():
    # the one the catch-all `else: hallucination` would silently absorb into the trust-fatal bucket.
    with pytest.raises(AssertionError):
        classify(_subs(1.0, 1.0, None), errored=False)


def test_partition_is_exhaustive_and_exclusive():
    # every legal answerable subscore state maps to exactly one bucket; the set covers all 5.
    legal = [
        (_subs(1.0, 1.0, 1.0), "correct"),
        (_subs(1.0, 1.0, 0.0), "hallucination"),
        (_subs(1.0, 0.0, None), "over_refusal"),
        (_subs(0.0, None, None), "format_fail"),
    ]
    seen = {classify(s, errored=False) for s, _ in legal}
    seen.add(classify(_subs(1.0, 1.0, 1.0), errored=True))  # errored
    assert seen == {"correct", "hallucination", "over_refusal", "format_fail", "errored"}
    for s, want in legal:
        assert classify(s, errored=False) == want


# --- the switcher/control SPLIT machinery (pass 2), on synthetic data — NO live calls ----------


def _inst(kind=None):
    params = {"x": 1} if kind is None else {"kind": kind, "switcher_name": f"Sen. {kind}"}
    return Instance(
        instance_id="i",
        template_id="t",
        tier="C",
        params=params,
        prompt="?",
        gold={"D"},
        grader="set_match",
        is_refusal=False,
    )


def _cell(model, surface, kind, *, halluc=0.0, correct=0.0, by_switcher=None):
    buckets = ("correct", "hallucination", "over_refusal", "format_fail", "errored")
    rates = dict.fromkeys(buckets, 0.0)
    rates["correct"], rates["hallucination"] = correct, halluc
    return {
        "model": model,
        "surface": surface,
        "kind": kind,
        "rates": rates,
        "by_switcher": by_switcher or {},
    }


class TestPartitionByKind:
    def test_splits_switcher_and_control(self):
        insts = [_inst("switcher"), _inst("control"), _inst("switcher")]
        by_kind = _partition_by_kind(insts)
        assert sorted(by_kind) == ["control", "switcher"]
        assert len(by_kind["switcher"]) == 2 and len(by_kind["control"]) == 1

    def test_no_kind_collapses_to_all(self):
        # vote_lookup (pass 1) has no kind -> a single "all" bucket, so pass 1 is unchanged.
        by_kind = _partition_by_kind([_inst(), _inst()])
        assert list(by_kind) == ["all"] and len(by_kind["all"]) == 2


class TestDelta:
    def test_switcher_delta_isolates_the_moat(self):
        # web hallucinates on switchers (0.6) while ours doesn't (0.0); control ties -> the headline
        # delta is read on the SWITCHER subset, never averaged with the control.
        runs = [
            _cell("haiku", "ours", "switcher", halluc=0.0),
            _cell("haiku", "web", "switcher", halluc=0.6),
            _cell("haiku", "ours", "control", halluc=0.0),
            _cell("haiku", "web", "control", halluc=0.0),
        ]
        assert _delta(runs, "haiku", "switcher", "hallucination") == pytest.approx(0.6)
        assert _delta(runs, "haiku", "control", "hallucination") == pytest.approx(0.0)

    def test_delta_averages_over_repeats(self):
        runs = [
            _cell("s", "ours", "switcher", correct=1.0),
            _cell("s", "web", "switcher", correct=0.4),
            _cell("s", "web", "switcher", correct=0.6),  # 2 web reps -> mean 0.5
        ]
        assert _delta(runs, "s", "switcher", "correct") == pytest.approx(-0.5)

    def test_none_when_an_arm_is_absent(self):
        runs = [_cell("s", "ours", "switcher", halluc=0.0)]  # no web cell
        assert _delta(runs, "s", "switcher", "hallucination") is None


class TestAggregateBySwitcher:
    def test_merges_bucket_counts_across_reps(self):
        cells = [
            _cell("s", "web", "switcher", by_switcher={"Amash": {"hallucination": 1}}),
            _cell(
                "s",
                "web",
                "switcher",
                by_switcher={"Amash": {"hallucination": 1, "correct": 1}, "Sinema": {"correct": 1}},
            ),
        ]
        agg = _aggregate_by_switcher(cells)
        assert agg["Amash"]["hallucination"] == 2 and agg["Amash"]["correct"] == 1
        assert agg["Sinema"]["correct"] == 1


# --- Round 2R: resolve-time split binding ------------------------------------------------------
def test_bind_split_defaults_and_binding():
    from types import SimpleNamespace

    from lab.ablation import _bind_split

    calls = {}

    def gen(conn, n, seed, pre, *, split="all"):
        calls["split"] = split
        return []

    t = SimpleNamespace(
        name="lift_x", template_id="lift.x", generate=gen, split_aware=True, default_split="all"
    )
    # unspecified -> template default ('all' for round-1 lift templates: --resume back-compat)
    bound = _bind_split(t, None)
    bound.generate(None, 1, 42, None)
    assert calls["split"] == "all"
    # explicit dev binds through the partial; prepare_run's positional call shape is preserved
    _bind_split(t, "dev").generate(None, 1, 42, None)
    assert calls["split"] == "dev"
    # an E1-style template defaults to dev when unspecified (forgotten flag cannot leak holdout)
    e1 = SimpleNamespace(
        name="lift_e1", template_id="lift.e1", generate=gen, split_aware=True, default_split="dev"
    )
    _bind_split(e1, None).generate(None, 1, 42, None)
    assert calls["split"] == "dev"


def test_bind_split_hard_errors_on_non_split_aware():
    from types import SimpleNamespace

    import pytest as _pytest

    from lab.ablation import _bind_split

    frozen = SimpleNamespace(name="vote_lookup", template_id="family1.vote_lookup", generate=None)
    assert _bind_split(frozen, None) is frozen  # untouched without a request
    with _pytest.raises(SystemExit, match="not split-aware"):
        _bind_split(frozen, "dev")


def test_bind_split_pins_round6_twin_design():
    from types import SimpleNamespace

    from lab.ablation import _bind_split

    calls = []
    template = SimpleNamespace(
        name="fresh",
        template_id="lift.fresh",
        split_aware=True,
        twin_design_aware=True,
        default_split="dev",
        generate=lambda *args, **kwargs: calls.append(kwargs),
    )
    bound = _bind_split(template, "dev", "eval", "r6_ambiguous_v1")
    bound.generate(None, 1, 1, None)
    assert calls == [{"split": "dev", "train_split": "eval", "twin_design": "r6_ambiguous_v1"}]


def test_run_matrix_routes_manifest_only_to_admitted_output_namespace(tmp_path, monkeypatch):
    from lab.ablation import run_matrix

    monkeypatch.chdir(tmp_path)
    decision = _admitted_decision("authorized/matrix")
    _bypass_admission(monkeypatch, decision)

    assert run_matrix([], [], [], 1, 42, 1, run_id="namespace-test") == []

    authorized = tmp_path / "authorized" / "matrix" / "manifest_namespace-test.json"
    assert authorized.is_file()
    assert not (tmp_path / "lab" / "runs").exists()


def test_run_matrix_rejects_admission_for_a_different_run_before_output(tmp_path, monkeypatch):
    from lab.ablation import run_matrix

    monkeypatch.chdir(tmp_path)
    decision = _admitted_decision(run_id="different-run")
    _bypass_admission(monkeypatch, decision)

    with pytest.raises(RuntimeError, match="admission run_id.*matrix run_id"):
        run_matrix([], [], [], 1, 42, 1, run_id="requested-run")

    assert not (tmp_path / "authorized").exists()


def test_sampling_preflight_prerequisites_fail_before_manifest_output(tmp_path, monkeypatch):
    from lab.ablation import run_matrix

    monkeypatch.chdir(tmp_path)
    decision = _admitted_decision(run_id="invalid-preflight")
    _bypass_admission(monkeypatch, decision)

    with pytest.raises(RuntimeError, match="requires the structural overlap gate"):
        run_matrix(
            [],
            [],
            [],
            1,
            42,
            1,
            run_id="invalid-preflight",
            sampling_preflight=True,
        )

    assert not (tmp_path / "authorized").exists()


def test_resume_compares_full_matrix_spec_without_sampling_preflight(tmp_path, monkeypatch):
    from lab.ablation import run_matrix

    monkeypatch.chdir(tmp_path)
    decision = _admitted_decision(run_id="resume-spec")
    _bypass_admission(monkeypatch, decision)
    run_matrix([], [], [], 1, 42, 1, run_id="resume-spec", sampling_preflight=False)

    with pytest.raises(RuntimeError, match="frozen matrix spec moved.*n"):
        run_matrix(
            [],
            [],
            [],
            2,
            42,
            1,
            run_id="resume-spec",
            resume=True,
            sampling_preflight=False,
        )


def test_resume_rejects_authority_neutral_historical_manifest(tmp_path, monkeypatch):
    from lab.ablation import run_matrix
    from lab.manifest import RunManifest

    monkeypatch.chdir(tmp_path)
    decision = _admitted_decision(run_id="neutral")
    _bypass_admission(monkeypatch, decision)
    output_dir = tmp_path / "authorized" / "matrix"
    RunManifest(run_id="neutral", params={}, rollout_seed=42).save(output_dir)

    with pytest.raises(RuntimeError, match="authority-neutral|incomplete historical"):
        run_matrix([], [], [], 1, 42, 1, run_id="neutral", resume=True)


def test_run_cell_denial_precedes_solver_construction_and_output_creation(tmp_path, monkeypatch):
    import lab.ablation as ablation
    from lab.qualification import admission

    constructed = []

    def deny(*_args, **_kwargs):
        raise admission.AdmissionDeniedError("stale authority")

    monkeypatch.setattr(admission, "enforce_admission", deny)
    monkeypatch.setattr(ablation, "AgentSolver", lambda **_kwargs: constructed.append(True))
    output_dir = tmp_path / "must-not-exist"

    with pytest.raises(admission.AdmissionDeniedError, match="stale authority"):
        ablation._run_cell(
            "haiku",
            "ours",
            "all",
            [],
            object(),
            42,
            output_dir,
        )

    assert constructed == []
    assert not output_dir.exists()


def test_training_authority_is_snapshotted_from_signed_cas_before_rollout(tmp_path):
    from types import SimpleNamespace

    from lab.ablation import _bind_training_authority
    from lab.qualification.health import authority_snapshot_name
    from lab.qualification.store import LocalAuthorityStore
    from tests.test_lab.test_qualification_health import (
        _protocol,
        _training_inventory,
    )
    from tests.test_lab.test_qualification_health import (
        _row as qualified_row,
    )

    output = tmp_path / "run"
    output.mkdir()
    row = qualified_row()
    protocol = _protocol(row)
    (output / "expected.json").write_bytes(protocol.canonical_bytes())
    inventory, inventory_ref = _training_inventory(row)
    store = LocalAuthorityStore(tmp_path / "store")
    assert store.put_bytes(inventory.canonical_bytes()) == inventory_ref
    bound = []
    manifest = SimpleNamespace(
        expected_population_file="expected.json",
        add_artifact=lambda path, _root: bound.append(path.name),
    )
    decision = SimpleNamespace(
        request=SimpleNamespace(input_artifacts=(inventory_ref,))
    )
    _bind_training_authority(
        manifest,
        output_dir=output,
        coverage_registry_paths=SimpleNamespace(store_path=store.root),
        admission_decision=decision,
    )
    name = authority_snapshot_name(inventory_ref)
    assert bound == [name]
    assert (output / name).read_bytes() == inventory.canonical_bytes()

    with pytest.raises(RuntimeError, match="omits the training exposure inventory"):
        _bind_training_authority(
            manifest,
            output_dir=output,
            coverage_registry_paths=SimpleNamespace(store_path=store.root),
            admission_decision=SimpleNamespace(
                request=SimpleNamespace(input_artifacts=())
            ),
        )
