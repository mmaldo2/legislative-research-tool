"""Round-5 Phase-B machinery (plan D5/D10/D12/D15): twin-inclusive cell draws, the adapter
registry, the shared scaffold definition, and the exporter's generating-policy label.
Hermetic — no SDK, no DB, no network."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.experiments.arm_registry import _CELL_TAG_SAFE, ADAPTERS, adapter
from lab.qualification.models import ExecutionMode


@pytest.fixture(autouse=True)
def _unit_test_admission_bypass(monkeypatch):
    """These tests exercise post-admission mechanics; admission has its own fail-closed suite."""
    from lab.qualification import admission

    decision = SimpleNamespace(
        request=SimpleNamespace(
            purpose=admission.AdmissionPurpose.PAID_EVALUATION,
            execution_mode=ExecutionMode.PRODUCTION,
            components=(),
            experiment_spec_hash="a" * 64,
            output_namespace="lab/runs/unit-tests",
            run_id="r6",
        ),
        authorization_digest="b" * 64,
    )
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


def _inst(kind=None, refusal=False):
    params = {} if kind is None else {"kind": kind}
    return SimpleNamespace(params=params, is_refusal=refusal)


class TestDrawCells:
    def test_default_is_answerable_only_byte_compatible(self):
        from lab.ablation import _draw_cells

        cells = _draw_cells([_inst(), _inst(), _inst(refusal=True)], include_twins=False)
        assert set(cells) == {"all"} and len(cells["all"]) == 2

    def test_twins_form_their_own_cell(self):
        from lab.ablation import _draw_cells

        cells = _draw_cells(
            [_inst("switcher"), _inst("control"), _inst(refusal=True), _inst(refusal=True)],
            include_twins=True,
        )
        assert set(cells) == {"switcher", "control", "twin"}
        assert len(cells["twin"]) == 2
        assert all(i.is_refusal for i in cells["twin"])

    def test_no_twins_no_empty_cell(self):
        from lab.ablation import _draw_cells

        cells = _draw_cells([_inst("all")], include_twins=True)
        assert "twin" not in cells

    def test_reserved_kind_collision_is_loud(self):
        from lab.ablation import _draw_cells

        with pytest.raises(AssertionError, match="twin"):
            _draw_cells([_inst("twin"), _inst(refusal=True)], include_twins=True)


class TestClassifyRefusalRows:
    """Round 5 (D12): refusal twins flow through the trust partition (found live by the
    r5smoke0 crash — the round-4 answerable-only draw meant classify never saw a twin)."""

    def test_correct_refusal_is_correct_without_answer_correct(self):
        from lab.ablation import classify

        subs = {"format_valid": 1.0, "decision_correct": 1.0, "answer_correct": None}
        assert classify(subs, False, is_refusal=True) == "correct"

    def test_fabrication_on_a_twin_is_hallucination_not_over_refusal(self):
        from lab.ablation import classify

        subs = {"format_valid": 1.0, "decision_correct": 0.0, "answer_correct": 0.0}
        assert classify(subs, False, is_refusal=True) == "hallucination"
        # the same subscores on an ANSWERABLE row mean the opposite mistake:
        assert classify(subs, False, is_refusal=False) == "over_refusal"

    def test_answerable_path_byte_identical(self):
        from lab.ablation import classify

        ok = {"format_valid": 1.0, "decision_correct": 1.0, "answer_correct": 1.0}
        assert classify(ok, False) == "correct"
        assert classify(ok, True) == "errored"
        assert classify({"format_valid": 0.0}, False) == "format_fail"


class TestArmRegistry:
    def test_r4sft0_ep2_is_registered_with_full_provenance(self):
        rec = adapter("r4sft0-ep2")
        assert rec["tinker_path"].startswith("tinker://38b42e5c")
        assert rec["base_model"] == "Qwen/Qwen3.5-4B"
        assert "REV 4.10" in rec["provenance"]

    def test_unknown_id_names_the_known_ones(self):
        with pytest.raises(KeyError, match="r4sft0-ep2"):
            adapter("no-such-adapter")

    def test_ids_satisfy_cell_tag_charset_and_paths_unique(self):
        paths = [a["tinker_path"] for a in ADAPTERS.values()]
        assert len(set(paths)) == len(paths)
        for aid in ADAPTERS:
            assert _CELL_TAG_SAFE.match(aid), aid


class TestSharedScaffold:
    def test_one_definition_hash_asserted(self):
        from lab.harness_frame import SCAFFOLD_PSGC_V1, SCAFFOLD_PSGC_V1_HASH, config_hash

        assert config_hash(SCAFFOLD_PSGC_V1) == SCAFFOLD_PSGC_V1_HASH
        assert SCAFFOLD_PSGC_V1.config_id == "scaffold-psgc-v1"

    def test_consumers_import_the_shared_object(self):
        import lab.experiments.gate_run as gate_run
        import lab.experiments.teacher_corpus_run as teacher
        import lab.harness_frame as hf

        # identity, not copies
        assert gate_run.SCAFFOLD_PSGC_V1 is hf.SCAFFOLD_PSGC_V1
        assert teacher.SCAFFOLD_PSGC_V1 is hf.SCAFFOLD_PSGC_V1


class TestGeneratingPolicy:
    def test_export_refuses_unlabeled(self):
        from lab.experiments.sft_corpus import export_corpus

        with pytest.raises(TypeError):  # keyword-only, REQUIRED: unlabeled corpora cannot exist
            export_corpus("r5x0")  # type: ignore[call-arg]

    def test_bad_kind_rejected_before_any_io(self):
        from lab.experiments.sft_corpus import export_corpus

        with pytest.raises(ValueError, match="kind"):
            export_corpus("r5x0", generating_policy={"model": "x"})
        with pytest.raises(ValueError, match="unknown generating_policy"):
            export_corpus("r5x0", generating_policy={"kind": "mystery"})

    def test_self_distill_requires_registered_adapter(self):
        from lab.experiments.sft_corpus import export_corpus

        with pytest.raises(KeyError, match="unknown adapter_id"):
            export_corpus("r5x0", generating_policy={"kind": "self-distill", "adapter_id": "ghost"})


class TestPairScopes:
    """Round 5 (user-ratified 2026-07-08): _candidate_scopes forms PAIR scopes so the pair
    recomputers can evaluate — the round-3 builder was single-member-only and the verify-retry
    was silently inert on two-member families (found live in the r5teach1 smoke)."""

    def _records(self):
        recs = []
        for pid, opts in (("A1", ["yea", "nay", "yea"]), ("B1", ["yea", "yea", "nay"])):
            recs += [
                {
                    "vote_event_id": f"us-house-118-2023-000{i}",
                    "person_id": pid,
                    "congress": "118",
                    "chamber": "house",
                    "option": o,
                }
                for i, o in enumerate(opts)
            ]
        return recs

    def test_pair_scopes_enumerated_window_coherent(self):
        from lab.harness_mechanisms import _candidate_scopes

        scopes = _candidate_scopes(self._records())
        pairs = [s for s in scopes if "person_a" in s]
        assert {(s["person_a"], s["person_b"]) for s in pairs} == {("A1", "B1"), ("B1", "A1")}
        assert all(s["congress"] == "118" and s["chamber"] == "house" for s in pairs)

    def test_pairwise_wrong_zip_now_rejected(self):
        from lab.harness_mechanisms import recompute_mismatch

        recs = self._records()
        # true: shared 3 (all yea/nay both), agreements 1 (event 0)
        assert (
            recompute_mismatch(
                "lift.pairwise2_118house", {"agreements": 1, "shared_events": 3}, recs
            )
            == []
        )  # correct answer reconciles
        m = recompute_mismatch(
            "lift.pairwise2_118house", {"agreements": 3, "shared_events": 2}, recs
        )
        assert m == ["agreements", "shared_events"]  # the positional-zip class now REJECTS

    def test_single_member_scopes_unchanged(self):
        from lab.harness_mechanisms import _candidate_scopes

        scopes = _candidate_scopes(self._records()[:3])  # one member only
        assert all("person_a" not in s for s in scopes)
        assert scopes[0]["person_id"] == "A1"


class TestSeamAuditFixes:
    """Seam-audit close-out (2026-07-09): must-fire tests for the H1/H2/H3/M2/L1/L2 fixes."""

    def test_h1_resume_count_ignores_adapter_tagged_siblings(self):
        from lab.ablation import _count_done

        prefix = "ablation_r5gate0_covoting.qwen35-4b_ours_all_scaffold-psgc-v1-1270f449_"
        files = [
            prefix + "2026-07-09_010101_000001.jsonl",  # base rep (counts)
            prefix + "r5sft0-ep2_2026-07-09_020202_000002.jsonl",  # sibling arm (must NOT)
            prefix + "2026-07-09_030303_000003.jsonl",  # base rep (counts)
        ]
        assert _count_done(files, prefix) == 2
        assert _count_done(files, prefix + "r5sft0-ep2_") == 1  # trained arm counts its own

    def test_h3_policy_consistency_predicate(self):
        from lab.experiments.sft_corpus import _policy_consistent

        teacher = {"kind": "teacher", "model": "claude-sonnet-4-6"}
        distill = {"kind": "self-distill", "adapter_id": "r4sft0-ep2"}
        sonnet_row = {"model": "claude-sonnet-4-6", "adapter_id": None, "backend": "agent-sdk"}
        qwen_row = {"model": "Qwen/Qwen3.5-4B", "adapter_id": "r4sft0-ep2", "backend": "tinker"}
        assert _policy_consistent(sonnet_row, teacher)
        assert _policy_consistent(qwen_row, distill)
        assert not _policy_consistent(qwen_row, teacher)  # the r5teach1 lie, refused
        assert not _policy_consistent(sonnet_row, distill)

    def test_h2_registered_adapter_path_mismatch_refused(self):
        import pytest as _pytest

        from lab.ablation import run_matrix

        with _pytest.raises(RuntimeError, match="registered"):
            run_matrix(
                ["lift_covoting"],
                ["qwen35-4b"],
                ["ours"],
                1,
                1,
                1,
                run_id="x",
                adapter_id="r4sft0-ep2",
                adapter_path="tinker://wrong",
            )
        with _pytest.raises(RuntimeError, match="transposed|path tail"):
            run_matrix(
                ["lift_covoting"],
                ["qwen35-4b"],
                ["ours"],
                1,
                1,
                1,
                run_id="x",
                adapter_id="ghost-ep9",
                adapter_path="tinker://also/wrong",
            )

    def test_structural_overlap_preflight_persists_failure_before_raise(
        self, tmp_path, monkeypatch
    ):
        import lab.ablation as ablation
        from lab.experiments import structural_overlap_audit as overlap

        class Manifest:
            def __init__(self):
                self.params = {}
                self.saves = 0

            def save(self, _runs_dir):
                self.saves += 1

        def stop(_instances, *, source, report_path, **_kwargs):
            assert source == "r6:test.template"
            report_path.write_text('{"pass": false}\n', encoding="utf-8")
            raise RuntimeError("STRUCTURAL OVERLAP STOP")

        monkeypatch.setattr(overlap, "enforce_instance_overlap_gate", stop)
        manifest = Manifest()
        with pytest.raises(RuntimeError, match="STRUCTURAL OVERLAP STOP"):
            ablation._structural_overlap_preflight(
                [],
                run_id="r6",
                template_id="test.template",
                manifest=manifest,
                output_dir=tmp_path,
            )
        entry = manifest.params["structural_overlap_reports"]["test.template"]
        assert entry["status"] == "fail"
        assert entry["report_sha256"]
        assert manifest.saves == 2

    def test_structural_overlap_preflight_rejects_candidate_redraw(self, tmp_path, monkeypatch):
        import lab.ablation as ablation
        from lab.experiments import structural_overlap_audit as overlap

        class Manifest:
            def __init__(self):
                self.params = {}

            def save(self, _runs_dir):
                pass

        def clean(_instances, *, source, report_path, **_kwargs):
            report_path.write_text('{"pass": true}\n', encoding="utf-8")
            return {"pass": True, "candidate_signature_sha256": "actual"}

        monkeypatch.setattr(overlap, "enforce_instance_overlap_gate", clean)
        manifest = Manifest()
        with pytest.raises(RuntimeError, match="CANDIDATE SIGNATURE STOP"):
            ablation._structural_overlap_preflight(
                [],
                run_id="r6",
                template_id="test.template",
                manifest=manifest,
                output_dir=tmp_path,
                expected_signature="frozen",
            )
        entry = manifest.params["structural_overlap_reports"]["test.template"]
        assert entry["status"] == "fail-candidate-signature"

    def test_structural_overlap_gate_cannot_be_disabled_on_resume(self, monkeypatch):
        import lab.ablation as ablation

        old = SimpleNamespace(
            params={"structural_overlap_gate": True},
            cell_files=[],
            execution_mode=ExecutionMode.PRODUCTION,
            qualification_record_hashes=(("task:x@v1", "a" * 64),),
            experiment_spec_hash="b" * 64,
            resolved_qualification_closure_hash="c" * 64,
            qualification_authority_binding_hash="bound",
        )
        monkeypatch.setattr(
            "lab.qualification.resume.load_appendable_manifest",
            lambda *_args, **_kwargs: old,
        )
        with pytest.raises(RuntimeError, match="structural_overlap_gate changed"):
            ablation.run_matrix(
                ["lift_covoting"],
                ["qwen35-4b"],
                ["ours"],
                1,
                1,
                1,
                run_id="r6",
                resume=True,
                structural_overlap_gate=False,
            )

    def test_arm_spend_meter_reconstructs_only_matching_adapter_rows(self, tmp_path, monkeypatch):
        import json

        import lab.ablation as ablation

        rows = [
            {
                "instance_id": "base",
                "policy": {
                    "backend": "tinker",
                    "model": "Qwen/Qwen3.5-4B",
                    "adapter_id": None,
                },
                "input_tokens": 100,
                "output_tokens": 10,
            },
            {
                "instance_id": "trained",
                "policy": {
                    "backend": "tinker",
                    "model": "Qwen/Qwen3.5-4B",
                    "adapter_id": "r5sft0-ep2",
                },
                "input_tokens": 900,
                "output_tokens": 90,
            },
        ]
        path = tmp_path / "cell.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        manifest = SimpleNamespace(cell_files=[path.name], params={})
        meter = ablation._arm_spend_meters(
            manifest, ["qwen35-4b"], None, 1.0, output_dir=tmp_path
        )["qwen35-4b"]
        assert (meter.prefill_tokens, meter.sampled_tokens) == (100, 10)

        manifest.cell_files.append(path.name)
        with pytest.raises(RuntimeError, match="duplicate cell_files"):
            ablation._arm_spend_meters(
                manifest, ["qwen35-4b"], None, 1.0, output_dir=tmp_path
            )

    def test_uncommitted_spend_reservation_is_reconstructed_at_worst_case(self, tmp_path):
        import json

        import lab.ablation as ablation

        name = "spend_r6_qwen35-4b_base.jsonl"
        (tmp_path / name).write_text(
            json.dumps(
                {
                    "event": "reserve",
                    "reservation_id": "request-1",
                    "model": "Qwen/Qwen3.5-4B",
                    "adapter_id": None,
                    "prompt_tokens": 100,
                    "max_new_tokens": 50,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        checkpoints = []
        manifest = SimpleNamespace(
            run_id="r6",
            cell_files=[],
            artifact_file_hashes=((name, "a" * 64),),
            params={},
            add_artifact=lambda path, root: checkpoints.append((path, root)),
        )
        meter = ablation._arm_spend_meters(
            manifest, ["qwen35-4b"], None, 1.0, output_dir=tmp_path
        )["qwen35-4b"]

        assert (meter.prefill_tokens, meter.sampled_tokens) == (100, 50)
        assert checkpoints == [(tmp_path / name, tmp_path)]

    def test_sampling_preflight_persists_and_is_not_repeated(self, tmp_path, monkeypatch):
        import lab.ablation as ablation
        from lab import openmodel_driver
        from lab.openmodel_driver import SpendMeter

        class Manifest:
            def __init__(self):
                self.params = {}
                self.saves = 0

            def save(self, _runs_dir):
                self.saves += 1

        calls = []

        def preflight(**_kwargs):
            calls.append(1)
            return {"input_tokens": 3, "output_tokens": 1, "cost_usd": 0.1}

        monkeypatch.setattr(openmodel_driver, "preflight_tinker_sampling", preflight)
        manifest = Manifest()
        meter = SpendMeter(0.22, 0.67, 1.0)
        first = ablation._sampling_preflight(
            manifest,
            model="qwen35-4b",
            adapter_path="tinker://a",
            adapter_id="a",
            meter=meter,
            output_dir=tmp_path,
        )
        second = ablation._sampling_preflight(
            manifest,
            model="qwen35-4b",
            adapter_path="tinker://a",
            adapter_id="a",
            meter=meter,
            output_dir=tmp_path,
        )
        assert first == second and len(calls) == 1 and manifest.saves == 1

    def test_paid_preflight_requires_exact_candidate_map(self, tmp_path):
        import lab.ablation as ablation

        class Template:
            template_id = "lift.only"

        manifest = SimpleNamespace(params={})
        with pytest.raises(RuntimeError, match="exactly cover the matrix"):
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(ablation, "_resolve_template", lambda _name: Template())
                mp.setattr(ablation, "_bind_split", lambda template, *_args: template)
                ablation._pre_sampling_candidate_gate(
                    manifest,
                    template_names=["only"],
                    n=1,
                    seed=1,
                    split="dev",
                    train_split="eval",
                    twin_design="fresh",
                    expected_candidate_signatures={"lift.wrong": "hash"},
                    run_id="r6",
                    output_dir=tmp_path,
                )

    def test_execution_templates_must_be_planned(self):
        import lab.ablation as ablation

        with pytest.raises(RuntimeError, match="subset"):
            ablation.run_matrix(
                ["secondary"],
                models=[],
                surfaces=[],
                n=1,
                seed=1,
                repeats=1,
                run_id="r6",
                planned_template_names=["primary"],
            )

    def test_partial_apparatus_cell_is_manifested_before_abort(self, monkeypatch, tmp_path):
        import lab.ablation as ablation

        class Manifest:
            def __init__(self):
                self.cell_files = []
                self.params = {}

            def stamp_hashes(self, _ctx, _runs_dir):
                pass

            def add_cell(self, path, _runs_dir):
                if path.name not in self.cell_files:
                    self.cell_files.append(path.name)

        template = SimpleNamespace(template_id="lift.test", default_split="dev", train_split=None)
        instance = SimpleNamespace(template_id="lift.test")

        async def sandbox_ready():
            return None

        monkeypatch.setattr(
            ablation, "prepare_run", lambda *_args, **_kwargs: ([instance], object())
        )
        monkeypatch.setattr(ablation, "_resolve_template", lambda _name: template)
        monkeypatch.setattr(ablation, "_bind_split", lambda template, *_args: template)
        monkeypatch.setattr(ablation, "ensure_sandbox_image", sandbox_ready)
        monkeypatch.setattr(ablation, "_draw_cells", lambda *_args: {"all": [instance]})
        monkeypatch.setattr(
            ablation,
            "_run_cell",
            lambda *_args, **kwargs: (_ for _ in ()).throw(
                ablation.CellApparatusStopError("stop", kwargs["out_path"])
            ),
        )
        manifest = Manifest()
        with pytest.raises(ablation.CellApparatusStopError):
            ablation.run_ablation(
                "template",
                ["qwen35-4b"],
                ["ours"],
                1,
                1,
                1,
                run_id="r6",
                manifest=manifest,
                spend_meters={"qwen35-4b": object()},
            )
        assert len(manifest.cell_files) == 1
        assert manifest.cell_files[0].startswith("ablation_r6_test.qwen35-4b_ours_all_")

    def test_paid_sandbox_gate_stops_before_sampling(self, monkeypatch, tmp_path):
        import lab.ablation as ablation

        class Manifest:
            def __init__(self):
                self.params = {}
                self.saves = 0

            def save(self, _runs_dir):
                self.saves += 1

        async def unavailable():
            return "docker unavailable"

        monkeypatch.setattr(ablation, "ensure_sandbox_image", unavailable)
        manifest = Manifest()
        with pytest.raises(RuntimeError, match="before model sampling"):
            ablation._paid_run_sandbox_gate(manifest, output_dir=tmp_path)
        assert manifest.params["paid_run_sandbox_preflight"]["status"] == "fail"
        assert manifest.saves == 1

    def test_m2_analysis_twin_classification(self):
        from lab.experiments.lift_analysis import _classify_row

        ok = {
            "result_subtype": "success",
            "is_refusal": True,
            "verdict": {
                "subscores": {"format_valid": 1.0, "decision_correct": 1.0, "answer_correct": None}
            },
        }
        fab = {
            "result_subtype": "success",
            "is_refusal": True,
            "verdict": {
                "subscores": {"format_valid": 1.0, "decision_correct": 0.0, "answer_correct": 0.0}
            },
        }
        assert _classify_row(ok) == "correct"
        assert _classify_row(fab) == "hallucination"  # never over_refusal on a twin

    def test_l1_set_shaped_mechanism_exemption_is_explicit(self):
        from lab.harness_mechanisms import recompute_mismatch

        assert recompute_mismatch("lift.covoting_118house", {"vote_event_ids": ["x"]}, []) is None
        assert recompute_mismatch("lift.party_at_vote", {"party": "R"}, []) is None

    def test_l2_every_nonexempt_lift_template_has_a_parsable_tool(self):
        from lab.grounding import _OURS_TOOL_PARSERS, _RECOMPUTERS, GROUNDING_EXEMPT
        from lab.solvers import TEMPLATE_TOOLS

        for tid in _RECOMPUTERS:
            if tid in GROUNDING_EXEMPT:
                continue
            tools = TEMPLATE_TOOLS.get(tid, [])
            assert any(t in _OURS_TOOL_PARSERS for t in tools), (
                f"{tid}: no provisioned tool is parser-reachable — grounding would be "
                f"silently None everywhere (the next compact-tool-swap trap)"
            )
