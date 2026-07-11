"""Round 4 Phase-3 TEACHER CORPUS generation (plan Phase 3; committed so any session can
launch/resume it — post-7/7 continuity).

Runs sonnet_ours under scaffold-psgc-v1 on dev-TRAIN members over the ratified portfolio,
capturing the FULL-FIDELITY MESSAGE STREAM (extras["message_stream"], the round-4 recorder in
solvers._asolve_sdk) into a per-template sidecar JSONL alongside the ordinary trace rows.
Refusal twins are INCLUDED (correct-refusal demonstrations are corpus candidates — the
curation filter split happens at EXPORT: answerable rows via training_reward_for_row,
refusal rows via passed-decision; this script only generates and records).

Resume: per (instance_id, rep) keys read from the sidecar — re-launching skips completed
rollouts. A trace row whose sidecar row is missing (crash window: the trace writes inside
solve_grade_write, the sidecar row after) is simply EXCLUDED at export and tallied — never
an error. Ingestion quiescence enforced by stamp_hashes (fingerprint drift = fresh run_id).

    PYTHONPATH=. python -m lab.experiments.teacher_corpus_run           # full plan
    TEACH_SMOKE=1 PYTHONPATH=. python -m lab.experiments.teacher_corpus_run  # 2-rollout smoke
"""

import hashlib
import json
import os
import time
from pathlib import Path

from lab.ablation import _bind_split
from lab.experiments.lift_instances import LIFT_TEMPLATES
from lab.experiments.sft_corpus import _load_sidecars
from lab.harness import prepare_run, solve_grade_write
from lab.manifest import RunManifest
from lab.qualification.resume import (
    assert_production_resume,
    load_appendable_manifest,
    recover_corpus_append,
)
from lab.solvers import AgentSolver
from src.ingestion.vote_parsers import OPTION_BUCKETS

# TEACH_RUN_ID env override: the r4teach0 run was stamp-hash-killed at the template
# boundary (module-hashed files edited mid-run — the guard working as designed); its
# completed briefing cells stay under r4teach0, member_summary re-runs under a FRESH id.
RUN_ID = os.environ.get(
    "TEACH_RUN_ID", "r4teach0-smoke" if os.environ.get("TEACH_SMOKE") else "r4teach0"
)
SEED = 4420
TEACHER_MODEL = "claude-sonnet-4-6"

# TEACHER-ONLY steering (matched-pair-legal: the invariant pins the STUDENT's rendered context —
# the exporter renders the student's canonical system prompt, never this one). Without it the
# teacher PASTES the 30k-char record into its run_python code (smoke finding) — assistant-turn
# tokens the student would have to REGURGITATE (cap 2k) and rotten training signal. Reading
# /sandbox/inputs/observations.json is identically available to the student.
_TEACHER_STEER = (
    "\n\nWhen you use run_python, READ your previously retrieved data from the mounted file "
    "/sandbox/inputs/observations.json (a JSON list of your prior tool calls with their full "
    "results). NEVER paste retrieved data into your code as a literal — keep scripts short and "
    "load from that file."
)
# Round 5 (plan D15): ONE shared definition, import-time hash-asserted at its home.
from lab.harness_frame import SCAFFOLD_PSGC_V1, SCAFFOLD_PSGC_V1_HASH  # noqa: E402

# (template_key, n_answerable, reps) — ratified: corpus = BOTH families, briefing-weighted.
PLAN = [("lift_briefing", 180, 2), ("lift_member_summary", 100, 2)]
if os.environ.get("TEACH_ONLY"):  # e.g. TEACH_ONLY=lift_member_summary
    PLAN = [x for x in PLAN if x[0] == os.environ["TEACH_ONLY"]]
    if not PLAN:  # seam-audit L4: a typo'd filter must not "complete" an empty run
        raise SystemExit(f"TEACH_ONLY={os.environ['TEACH_ONLY']!r} matches no PLAN entry")
if os.environ.get("TEACH_SMOKE"):
    PLAN = [("lift_briefing", 2, 1)]


def _sidecar_path(output_dir: Path, template_id: str) -> Path:
    slug = template_id.split(".")[-1]
    return output_dir / f"teacher_stream_{RUN_ID}_{slug}.jsonl"


def _done_keys(path: Path) -> set[tuple[str, int]]:
    if not path.exists():
        return set()
    return set(_load_sidecars([path], expected_run_id=RUN_ID))


def _frozen_params() -> dict:
    return {
        "purpose": "round4_teacher_corpus",
        "teacher": TEACHER_MODEL,
        "backend": "agent-sdk",
        "split": "dev",
        "train_split": "train",
        "plan": PLAN,
        "timeout_s": 600.0,
        "max_turns": 20,
        "harness_configs": [
            {"config_id": SCAFFOLD_PSGC_V1.config_id, "config_hash": SCAFFOLD_PSGC_V1_HASH}
        ],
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
    if admission_decision.request.run_id != RUN_ID:
        raise RuntimeError("teacher corpus run_id differs from its admission decision")
    output_dir = admitted_output_dir(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    frozen_params = _frozen_params()
    from lab.qualification.admission import enforce_runtime_components
    from lab.qualification.models import ComponentKind

    templates = {
        _bind_split(LIFT_TEMPLATES[key], "dev", "train").template_id for key, _, _ in PLAN
    }
    admission_decision = enforce_runtime_components(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
        actual={
            ComponentKind.TASK: templates,
            ComponentKind.SUBMISSION_SCHEMA: templates,
            ComponentKind.BACKEND: {"agent-sdk"},
            ComponentKind.TOOL_SURFACE: {"ours"},
            ComponentKind.HARNESS_CONFIG: {SCAFFOLD_PSGC_V1.config_id},
            ComponentKind.MODEL: {TEACHER_MODEL},
        },
    )
    try:
        manifest = load_appendable_manifest(RUN_ID, output_dir)
        resuming = True
        assert_production_resume(
            manifest,
            run_id=RUN_ID,
            rollout_seed=SEED,
            frozen_params=frozen_params,
        )
        manifest.bind_admission(admission_controller, admission_decision, output_dir)
    except FileNotFoundError:
        resuming = False
        manifest = RunManifest(
            run_id=RUN_ID,
            params=frozen_params,
            rollout_seed=SEED,
        )
    manifest.bind_admission(admission_controller, admission_decision, output_dir)
    t0 = time.monotonic()
    for key, n, reps in PLAN:
        template = _bind_split(LIFT_TEMPLATES[key], "dev", "train")
        instances, ctx = prepare_run(
            template, n, SEED, set(OPTION_BUCKETS),
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            admission_purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        expected_keys = [
            [inst.instance_id, rep] for rep in range(reps) for inst in instances
        ]
        expected_ledger = manifest.params.setdefault("expected_rollout_keys", {})
        prior_expected = expected_ledger.get(template.template_id)
        if prior_expected is not None and prior_expected != expected_keys:
            raise RuntimeError(
                f"resume expected rollout plan moved for {template.template_id}"
            )
        expected_ledger[template.template_id] = expected_keys
        manifest.params.setdefault("split_resolved", {})[template.template_id] = "dev"
        manifest.params.setdefault("train_split_resolved", {})[template.template_id] = "train"
        manifest.stamp_hashes(ctx, output_dir)  # fingerprint drift mid-run -> hard error
        if resuming:
            recover_corpus_append(
                manifest,
                runs_dir=output_dir,
                run_id=RUN_ID,
                template_id=template.template_id,
            )
        sidecar = _sidecar_path(output_dir, template.template_id)
        done = _done_keys(sidecar)
        cell_path = output_dir / f"teacher_{RUN_ID}_{template.template_id.split('.')[-1]}.jsonl"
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
        for rep in range(reps):
            todo = [i for i in instances if (i.instance_id, rep) not in done]
            if not todo:
                continue
            print(f"[{key} rep{rep}] {len(todo)}/{len(instances)} to run", flush=True)
            from lab.solvers import _AGENT_SYSTEM_PROMPT

            solver = AgentSolver(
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
                        todo, [solver], ctx, SEED, fh,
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
                                    "run_id": RUN_ID,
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
                        n_asst = sum(
                            1
                            for m in (x.get("message_stream") or [])
                            if m.get("role") == "assistant"
                        )
                        print(
                            f"  {inst.instance_id.split(':')[-1]} rep{rep} "
                            f"{x.get('result_subtype')} passed={verdict.passed} "
                            f"stream_turns={n_asst} "
                            f"[{(time.monotonic() - t0) / 60:.0f}m]",
                            flush=True,
                        )
            finally:
                solver.close()
            manifest.add_cell(cell_path, output_dir)
            manifest.add_artifact(sidecar, output_dir)
    print(f"DONE in {(time.monotonic() - t0) / 3600:.1f}h", flush=True)


if __name__ == "__main__":
    from lab.qualification.admission import AdmissionPurpose
    from lab.qualification.operator import load_operator_context

    _controller, _decision = load_operator_context(
        expected_purpose=AdmissionPurpose.PAID_EVALUATION
    )
    main(admission_controller=_controller, admission_decision=_decision)
