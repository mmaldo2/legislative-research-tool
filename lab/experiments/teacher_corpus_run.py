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

import json
import os
import time
from pathlib import Path

from lab.ablation import _bind_split
from lab.experiments.lift_instances import LIFT_TEMPLATES
from lab.harness import RUNS_DIR, prepare_run, solve_grade_write
from lab.harness_frame import HarnessConfig, MechanismSpec, config_hash
from lab.manifest import RunManifest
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
SCAFFOLD_PSGC_V1 = HarnessConfig(
    config_id="scaffold-psgc-v1",
    pre_submit_validators=(MechanismSpec.make("pre_submit_grounding_check_freshpath"),),
    max_rejections=2,
    min_retry_headroom_s=150.0,
    method_scaffolds=(MechanismSpec.make("briefing_method_recipe"),),
)
_PROMOTED = "1270f449285ba0034d8e9738618b48d5987d16588e04889f1c90f8ea68337d15"
assert config_hash(SCAFFOLD_PSGC_V1) == _PROMOTED

# (template_key, n_answerable, reps) — ratified: corpus = BOTH families, briefing-weighted.
PLAN = [("lift_briefing", 180, 2), ("lift_member_summary", 100, 2)]
if os.environ.get("TEACH_ONLY"):  # e.g. TEACH_ONLY=lift_member_summary
    PLAN = [x for x in PLAN if x[0] == os.environ["TEACH_ONLY"]]
if os.environ.get("TEACH_SMOKE"):
    PLAN = [("lift_briefing", 2, 1)]


def _sidecar_path(template_id: str) -> Path:
    slug = template_id.split(".")[-1]
    return RUNS_DIR / f"teacher_stream_{RUN_ID}_{slug}.jsonl"


def _done_keys(path: Path) -> set[tuple[str, int]]:
    if not path.exists():
        return set()
    done = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            done.add((r["instance_id"], r["rep"]))
        except (ValueError, KeyError):
            continue  # torn tail tolerated
    return done


def main() -> None:
    try:
        manifest = RunManifest.load(RUN_ID, RUNS_DIR)
        print(f"RESUME {RUN_ID}: {len(manifest.cell_files)} cell files known")
    except FileNotFoundError:
        manifest = RunManifest(
            run_id=RUN_ID,
            params={
                "purpose": "round4_teacher_corpus",
                "teacher": TEACHER_MODEL,
                "backend": "agent-sdk",
                "split": "dev",
                "train_split": "train",
                "plan": PLAN,
                "timeout_s": 600.0,
                "max_turns": 20,
                "harness_configs": [
                    {"config_id": SCAFFOLD_PSGC_V1.config_id, "config_hash": _PROMOTED}
                ],
            },
            rollout_seed=SEED,
        )
    manifest.save(RUNS_DIR)
    t0 = time.monotonic()
    for key, n, reps in PLAN:
        template = _bind_split(LIFT_TEMPLATES[key], "dev", "train")
        instances, ctx = prepare_run(template, n, SEED, set(OPTION_BUCKETS))
        manifest.params.setdefault("split_resolved", {})[template.template_id] = "dev"
        manifest.params.setdefault("train_split_resolved", {})[template.template_id] = "train"
        manifest.stamp_hashes(ctx, RUNS_DIR)  # fingerprint drift mid-run -> hard error
        sidecar = _sidecar_path(template.template_id)
        done = _done_keys(sidecar)
        cell_path = RUNS_DIR / f"teacher_{RUN_ID}_{template.template_id.split('.')[-1]}.jsonl"
        if cell_path.name not in manifest.cell_files:
            cell_path.touch()
            manifest.add_cell(cell_path, RUNS_DIR)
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
            )
            try:
                with (
                    open(cell_path, "a", encoding="utf-8") as fh,
                    open(sidecar, "a", encoding="utf-8") as sfh,
                ):
                    for _s, inst, verdict in solve_grade_write(todo, [solver], ctx, SEED, fh):
                        x = solver.trace_extras or {}
                        sfh.write(
                            json.dumps(
                                {
                                    "run_id": RUN_ID,
                                    "template_id": inst.template_id,
                                    "instance_id": inst.instance_id,
                                    "rep": rep,
                                    "result_subtype": x.get("result_subtype"),
                                    "passed": verdict.passed,
                                    "message_stream": x.get("message_stream") or [],
                                }
                            )
                            + "\n"
                        )
                        sfh.flush()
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
    print(f"DONE in {(time.monotonic() - t0) / 3600:.1f}h", flush=True)


if __name__ == "__main__":
    main()
