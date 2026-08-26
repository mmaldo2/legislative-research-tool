"""Round-5 Phase C hybrid corpus generation (REV 5.2-SFT §2) — BOTH teacher kinds through
one runner, one sidecar shape, one resume convention (the round-4 teacher_corpus_run
pattern, generalized per the REV 5.1 disposition):

    sonnet mode  (r5teach0): claude-sonnet-4-6 via agent-sdk teaches the transfer-WEAK
        families (covoting, pairwise2) — 150 answerable x 2 reps each + twins.
    distill mode (r5dist0): r4sft0-ep2 (registry) via OpenModelSolver SELF-DISTILLS the
        transfer-STRONG family (party_at_vote) — 200 answerable x 1 rep + twins.

D10 teacher-demonstrability checkpoint (pinned runbook rule): at 50 ELIGIBLE
(non-apparatus) episodes per family the runner PRINTS the keep-rate under the exporter's
own selection predicate; < 0.20 -> STOP and apply the pinned fallback (never silently).

    PYTHONPATH=. python -m lab.experiments.round5_corpus_run sonnet
    PYTHONPATH=. python -m lab.experiments.round5_corpus_run distill
    R5C_SMOKE=1 ... (2-instance smoke, run_id suffix -smoke, never exported)
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

from lab.ablation import _bind_split
from lab.experiments.arm_registry import adapter
from lab.experiments.lift_instances import LIFT_TEMPLATES
from lab.experiments.sft_corpus import _load_sidecars, training_reward_for_row
from lab.harness import prepare_run, solve_grade_write
from lab.harness_frame import SCAFFOLD_PSGC_V1
from lab.manifest import RunManifest
from lab.qualification.resume import (
    assert_production_resume,
    load_appendable_manifest,
    recover_corpus_append,
)
from src.ingestion.vote_parsers import OPTION_BUCKETS

SEED = 4520  # REV 5.2-SFT §2
TEACHER_MODEL = "claude-sonnet-4-6"
ADAPTER_ID = "r4sft0-ep2"
KEEP_RATE_CHECKPOINT = 50  # eligible episodes; the D10 rule reads the print
KEEP_RATE_FLOOR = 0.20

# Teacher-only steering (round-4, matched-pair-legal — the exporter renders the student's
# canonical context, never this): read retrieved data from the mounted observations file,
# never paste it into run_python literals.
_TEACHER_STEER = (
    "\n\nWhen you use run_python, READ your previously retrieved data from the mounted file "
    "/sandbox/inputs/observations.json (a JSON list of your prior tool calls with their full "
    "results). NEVER paste retrieved data into your code as a literal — keep scripts short and "
    "load from that file."
    # Round-5 extension (documented deviation, REV 5.2-SFT execution record): columnar-legend
    # DECODE guidance — the r5teach1 smoke showed the teacher comparing raw option indices
    # ACROSS two compact payloads whose legends order options differently. Method-of-reading-
    # the-tool steering, same legality class as the observations.json line (teacher-only; the
    # student sees only the resulting correct demonstrations; no gold, no answer values).
    " When a tool result is columnar (a `legend` plus `rows` of indices), DECODE it in your "
    "code before any cross-payload comparison: rebuild each record's full id by prepending "
    "that payload's legend.id_prefix to the row's suffix, and map each option_idx through "
    "THAT payload's own legend.options list — index orders differ between payloads. Never "
    "compare raw indices or row positions across two payloads; join records by their decoded "
    "full ids."
)

# Each mode names its SOLVER explicitly — the r5teach1 incident: _solver() keyed on
# `mode == "sonnet"`, so "sonnet-pairwise2" fell through to the distill branch and the
# TRAINED QWEN ran as the "teacher" under a manifest labeled sonnet (a generating-policy
# lie caught only by the crash). r5teach1 is BURNED: never export it.
MODES = {
    "sonnet": {
        "run_id": "r5teach0",
        "solver": "claude",
        "plan": [("lift_covoting", 150, 2), ("lift_pairwise2", 150, 2)],
        "policy": {"kind": "teacher", "model": TEACHER_MODEL},
    },
    # pairwise2 re-run: r5teach0's pairwise2 was pool-wedge apparatus; r5teach1 (the first
    # re-run id) is burned per above. r5teach3 is the clean pairwise2 corpus run.
    "sonnet-pairwise2": {
        "run_id": "r5teach3",
        "solver": "claude",
        "plan": [("lift_pairwise2", 150, 2)],
        "policy": {"kind": "teacher", "model": TEACHER_MODEL},
    },
    # covoting TOP-UP — r5teach0's rep1 (150 answerable) was pool-wedge apparatus; this
    # single rep restores the prereg's 150x2 volume. AFTER pairwise2 (agent-sdk sequential).
    "sonnet-covoting-topup": {
        "run_id": "r5teach2",
        "solver": "claude",
        "plan": [("lift_covoting", 150, 1)],
        "policy": {"kind": "teacher", "model": TEACHER_MODEL},
    },
    "distill": {
        "run_id": "r5dist0",
        "solver": "qwen-adapter",
        "plan": [("lift_party_at_vote", 200, 1)],
        "policy": {"kind": "self-distill", "adapter_id": ADAPTER_ID},
    },
}


def _solver(solver_kind: str, *, admission_controller, admission_decision):
    if solver_kind not in ("claude", "qwen-adapter"):  # seam-audit M1: closed allowlist —
        raise SystemExit(f"unknown solver kind {solver_kind!r}")  # never a fallthrough
    if solver_kind == "claude":
        from lab.solvers import _AGENT_SYSTEM_PROMPT, AgentSolver

        return AgentSolver(
            model=TEACHER_MODEL,
            backend="agent-sdk",
            surface="ours",
            max_turns=20,
            timeout_s=600.0,
            harness_config=SCAFFOLD_PSGC_V1,
            system_prompt=_AGENT_SYSTEM_PROMPT + _TEACHER_STEER,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
    from lab.openmodel_driver import OpenModelSolver

    rec = adapter(ADAPTER_ID)
    return OpenModelSolver(
        model=rec["base_model"],
        adapter_path=rec["tinker_path"],
        adapter_id=ADAPTER_ID,
        context_limit=65536,
        max_turns=20,
        timeout_s=600.0,
        max_spend_usd=25.0,  # inside the $40 corpus sub-cap with smoke headroom
        prefill_per_mtok=0.22,
        sample_per_mtok=0.67,
        harness_config=SCAFFOLD_PSGC_V1,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )


def _sidecar_path(output_dir: Path, run_id: str, template_id: str) -> Path:
    return output_dir / f"teacher_stream_{run_id}_{template_id.split('.')[-1]}.jsonl"


def _done_keys(path: Path, *, run_id: str) -> set:
    if not path.exists():
        return set()
    return set(_load_sidecars([path], expected_run_id=run_id))


def _frozen_params(cfg: dict, plan) -> dict:
    return {
        "purpose": "round5_hybrid_corpus",
        "generating_policy": cfg["policy"],
        "split": "dev",
        "train_split": "train",
        "plan": plan,
        "prereg": "REV 5.2-SFT f30f6c96",
    }


def main(*, admission_controller=None, admission_decision=None) -> None:
    from lab.qualification.admission import (
        AdmissionPurpose,
        admitted_output_dir,
        enforce_admission,
    )

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    mode = sys.argv[1]
    cfg = MODES[mode]
    # seam-audit M3: the sandbox preflight run_matrix always did — a missing Docker image
    # otherwise burns paid episodes as sandbox_infra until the D10 checkpoint notices.
    import asyncio

    from lab.ablation import ensure_sandbox_image

    infra = asyncio.run(ensure_sandbox_image())
    if infra:
        raise SystemExit(f"SANDBOX PREFLIGHT FAILED: {infra} — fix before spending")
    run_id = cfg["run_id"] + ("-smoke" if os.environ.get("R5C_SMOKE") else "")
    plan = [(k, 2, 1) for k, _, _ in cfg["plan"]] if os.environ.get("R5C_SMOKE") else cfg["plan"]
    if admission_decision.request.run_id != run_id:
        raise RuntimeError("round5 corpus run_id differs from its admission decision")
    output_dir = admitted_output_dir(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    frozen_params = _frozen_params(cfg, plan)
    from lab.qualification.admission import enforce_runtime_components
    from lab.qualification.models import ComponentKind

    templates = {_bind_split(LIFT_TEMPLATES[key], "dev", "train").template_id for key, _, _ in plan}
    is_teacher = cfg["solver"] == "claude"
    actual_runtime = {
        ComponentKind.TASK: templates,
        ComponentKind.SUBMISSION_SCHEMA: templates,
        ComponentKind.BACKEND: {"agent-sdk" if is_teacher else "tinker"},
        ComponentKind.TOOL_SURFACE: {"ours"},
        ComponentKind.HARNESS_CONFIG: {SCAFFOLD_PSGC_V1.config_id},
        ComponentKind.MODEL: {TEACHER_MODEL if is_teacher else adapter(ADAPTER_ID)["base_model"]},
        **({ComponentKind.MODEL_ADAPTER: {ADAPTER_ID}} if not is_teacher else {}),
    }
    admission_decision = enforce_runtime_components(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
        actual=actual_runtime,
    )

    try:
        manifest = load_appendable_manifest(run_id, output_dir)
        resuming = True
        assert_production_resume(
            manifest, run_id=run_id, rollout_seed=SEED, frozen_params=frozen_params
        )
        manifest.bind_admission(admission_controller, admission_decision, output_dir)
    except FileNotFoundError:
        resuming = False
        manifest = RunManifest(
            run_id=run_id,
            params=frozen_params,
            rollout_seed=SEED,
        )
    manifest.bind_admission(admission_controller, admission_decision, output_dir)
    t0 = time.monotonic()
    for key, n, reps in plan:
        template = _bind_split(LIFT_TEMPLATES[key], "dev", "train")
        instances, ctx = prepare_run(
            template,
            n,
            SEED,
            set(OPTION_BUCKETS),
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            admission_purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        expected_keys = [[inst.instance_id, rep] for rep in range(reps) for inst in instances]
        expected_ledger = manifest.params.setdefault("expected_rollout_keys", {})
        prior_expected = expected_ledger.get(template.template_id)
        if prior_expected is not None and prior_expected != expected_keys:
            raise RuntimeError(f"resume expected rollout plan moved for {template.template_id}")
        expected_ledger[template.template_id] = expected_keys
        manifest.params.setdefault("split_resolved", {})[template.template_id] = "dev"
        manifest.params.setdefault("train_split_resolved", {})[template.template_id] = "train"
        manifest.stamp_hashes(ctx, output_dir)
        if resuming:
            recover_corpus_append(
                manifest,
                runs_dir=output_dir,
                run_id=run_id,
                template_id=template.template_id,
            )
        sidecar = _sidecar_path(output_dir, run_id, template.template_id)
        done = _done_keys(sidecar, run_id=run_id)
        cell_path = output_dir / f"teacher_{run_id}_{template.template_id.split('.')[-1]}.jsonl"
        if cell_path.name not in manifest.cell_files:
            enforce_admission(
                admission_controller,
                admission_decision,
                purpose=AdmissionPurpose.PAID_EVALUATION,
            )
            cell_path.touch()
            sidecar.touch()
            manifest.add_cell(cell_path, output_dir)
            manifest.add_artifact(sidecar, output_dir)
        eligible = kept = 0
        checkpointed = False
        for rep in range(reps):
            todo = [i for i in instances if (i.instance_id, rep) not in done]
            if not todo:
                continue
            print(f"[{key} rep{rep}] {len(todo)}/{len(instances)} to run", flush=True)
            solver = _solver(
                cfg["solver"],
                admission_controller=admission_controller,
                admission_decision=admission_decision,
            )
            # LOUD identity line: the manifest's generating_policy must describe THIS solver.
            print(
                f"  solver = {type(solver).__name__} (mode {mode!r}, policy "
                f"{cfg['policy']['kind']!r})",
                flush=True,
            )
            # seam-audit M1: derive the expectation from the POLICY (the label being
            # protected), never from the same string the dispatch used.
            expect = "AgentSolver" if cfg["policy"]["kind"] == "teacher" else "OpenModelSolver"
            assert type(solver).__name__ == expect, "solver/policy mismatch — refusing to run"
            try:
                enforce_admission(
                    admission_controller,
                    admission_decision,
                    purpose=AdmissionPurpose.PAID_EVALUATION,
                )
                with (
                    open(cell_path, "a", encoding="utf-8") as fh,
                    open(sidecar, "a", encoding="utf-8") as sfh,
                ):
                    for _s, inst, verdict in solve_grade_write(
                        todo,
                        [solver],
                        ctx,
                        SEED,
                        fh,
                        admission_controller=admission_controller,
                        admission_decision=admission_decision,
                        admission_purpose=AdmissionPurpose.PAID_EVALUATION,
                    ):
                        x = solver.trace_extras or {}
                        fh.flush()
                        os.fsync(fh.fileno())
                        trace_row_sha256 = hashlib.sha256(
                            cell_path.read_bytes().splitlines()[-1]
                        ).hexdigest()
                        enforce_admission(
                            admission_controller,
                            admission_decision,
                            purpose=AdmissionPurpose.PAID_EVALUATION,
                        )
                        message_stream = x.get("message_stream") or []
                        from lab.trace import message_stream_sha256

                        stream_sha256 = message_stream_sha256(message_stream)
                        sfh.write(
                            json.dumps(
                                {
                                    "run_id": run_id,
                                    "template_id": inst.template_id,
                                    "instance_id": inst.instance_id,
                                    "rep": rep,
                                    "result_subtype": x.get("result_subtype"),
                                    "passed": verdict.passed,
                                    "trace_row_sha256": trace_row_sha256,
                                    "message_stream_sha256": stream_sha256,
                                    "message_stream": message_stream,
                                }
                            )
                            + "\n"
                        )
                        sfh.flush()
                        os.fsync(sfh.fileno())
                        enforce_admission(
                            admission_controller,
                            admission_decision,
                            purpose=AdmissionPurpose.PAID_EVALUATION,
                        )
                        manifest.add_cell(cell_path, output_dir)
                        manifest.add_artifact(sidecar, output_dir)
                        # D10 keep-rate bookkeeping via the EXPORTER'S OWN predicate.
                        row = {
                            "template_id": inst.template_id,
                            "is_refusal": inst.is_refusal,
                            "result_subtype": x.get("result_subtype"),
                            "trajectory": x.get("trajectory") or [],
                            "outcome": x.get("outcome"),
                            "coverage_assessment": x.get("coverage_assessment"),
                            "verdict": {
                                "passed": verdict.passed,
                                "subscores": verdict.subscores,
                            },
                        }
                        from lab.qualification.outcomes import typed_row_claim_excluded

                        typed_excluded = typed_row_claim_excluded(row)
                        if typed_excluded is False or (
                            typed_excluded is None
                            and x.get("result_subtype") not in ("sandbox_infra", "agent_infra")
                        ):
                            eligible += 1
                            if (inst.is_refusal and verdict.passed) or (
                                not inst.is_refusal and training_reward_for_row(row) == 1
                            ):
                                kept += 1
                        if eligible == KEEP_RATE_CHECKPOINT and not checkpointed:
                            checkpointed = True
                            rate = kept / eligible
                            print(
                                f"D10 CHECKPOINT [{key}]: keep-rate {kept}/{eligible} = "
                                f"{rate:.2f} (floor {KEEP_RATE_FLOOR})",
                                flush=True,
                            )
                            if rate < KEEP_RATE_FLOOR:
                                print(
                                    "D10 FLOOR BREACH — STOP; apply the pinned fallback "
                                    "(REV 5.2-SFT §2), never silently.",
                                    flush=True,
                                )
                                raise SystemExit(3)
                        print(
                            f"  {inst.instance_id.split(':')[-1]} rep{rep} "
                            f"{x.get('result_subtype')} passed={verdict.passed} "
                            f"[{(time.monotonic() - t0) / 60:.0f}m]",
                            flush=True,
                        )
            finally:
                # DISPOSE the shared engine pool on the solver's own loop (AgentSolver.close's
                # whole purpose). Skipping this orphans asyncpg connections on the dead loop and
                # progressively poisons the pool — the r5teach0 wedge: by the 4th solver
                # instance every find_people checkout drew a dead-loop connection and sonnet
                # (correctly, on its evidence) refused 50/50.
                close = getattr(solver, "close", None)
                if close:
                    close()
            manifest.add_cell(cell_path, output_dir)
            manifest.add_artifact(sidecar, output_dir)
        print(f"[{key}] family done: keep {kept}/{eligible} eligible", flush=True)
    print(f"{run_id} COMPLETE in {(time.monotonic() - t0) / 60:.0f}m", flush=True)


if __name__ == "__main__":
    from lab.qualification.admission import AdmissionPurpose
    from lab.qualification.operator import load_operator_context

    _controller, _decision = load_operator_context(
        expected_purpose=AdmissionPurpose.PAID_EVALUATION
    )
    main(admission_controller=_controller, admission_decision=_decision)
