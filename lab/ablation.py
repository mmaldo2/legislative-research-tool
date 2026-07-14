"""Tool-surface "moat" ablation — pass 1 (vote_lookup CONTROL).

Runs the matrix surface{ours, web} × model{...} over the vote_lookup ANSWERABLE arm (the frozen
template, reused unchanged), reusing AgentSolver(surface=...) on the agent-sdk backend — surface is
the SOLE variable (backend held constant). Reports the TRUST-WEIGHTED rates PER surface, separately
(accuracy / hallucination / over_refusal / format_fail / errored + retrieved-rate), so a
confident-wrong web answer is never hidden inside raw accuracy.

This is a MEASUREMENT, not a target: a TIE is the EXPECTED pass-1 outcome (a spurious moat on this
easy lookup = a broken metric). LIVE — real WebSearch + subscription calls; run MANUALLY, NOT CI.

Reuses the frozen load glue (harness.prepare_run) + the canonical write_trace chokepoint
(harness.solve_grade_write) — no bespoke trace artifact. Runs SEQUENTIALLY (the ANTHROPIC_API_KEY
pop/restore in _asolve_sdk is a process-global race; never parallelize cells in-process).
"""

import argparse
import asyncio
import functools
import hashlib
import json
import os
import re
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from lab import templates
from lab.experiments.lift_instances import LIFT_TEMPLATES
from lab.harness import TypedEvaluationIncidentError, prepare_run, solve_grade_write
from lab.harness_frame import BASELINE, config_hash
from lab.manifest import RunManifest
from lab.solvers import _SANDBOX_IMAGE, AgentSolver, ensure_sandbox_image
from lab.trace import normalized_file_bytes
from src.ingestion.vote_parsers import OPTION_BUCKETS

_MODEL_IDS = {
    "haiku": "claude-haiku-4-5",
    "sonnet": "claude-sonnet-4-6",
    "opus": "claude-opus-4-8",  # pre-registered frontier (harness-lift study rev 4.2)
}

# Round 4 open-model trainees (plan decision 5): registry key -> (Tinker base-model id,
# context limit, prefill $/Mtok, sample $/Mtok) per the 1a menu snapshot. Keys are the cell-tag
# model component and MUST match _CELL_TAG_SAFE (no '_' — it is the tag field separator).
# The fallback queue (Nemotron-3-Nano-30B-A3B -> gpt-oss-20b) joins here ONLY if its pinned
# trigger fires (both primaries weak-side out-of-band or context-eliminated).
_OPENMODEL_IDS = {
    "qwen3-8b": ("Qwen/Qwen3-8B", 32768, 0.13, 0.40),
    "qwen35-4b": ("Qwen/Qwen3.5-4B", 65536, 0.22, 0.67),
}
_CELL_TAG_SAFE = re.compile(r"^[a-z0-9.-]+$")  # resume-prefix safety: '_' separates tag fields


def _production_output_dir(admission_controller, admission_decision) -> Path:
    """Return the sole filesystem authority granted by production admission."""
    from lab.qualification.admission import AdmissionPurpose, admitted_output_dir

    return admitted_output_dir(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )


def _reject_round6_on_legacy_matrix_runner(admission_controller, admission_decision) -> None:
    """Keep the frozen U7r2 contract off the resumable legacy cell runner.

    Round 6 requires its compiler-produced request envelopes and append-only experiment ledger.
    The generic matrix runner writes per-cell files and supports resume, so accepting the same
    spec here would silently bypass U7's ordering, retry, and attempt-history predicates.
    """

    import json

    from lab.qualification.admission import snapshot_input_artifacts

    # `run_matrix` has already crossed both strict admission checks.  Unit tests for
    # post-admission mechanics deliberately replace those checks with lightweight test
    # doubles; only real, schema-validated authority can name a Round-6 experiment.
    request = admission_decision.request
    if not hasattr(request, "input_artifacts"):
        return
    spec_refs = tuple(
        item for item in request.input_artifacts if item.sha256 == request.experiment_spec_hash
    )
    if len(spec_refs) != 1:
        raise RuntimeError(
            "admitted experiment spec bytes differ from the request identity or are duplicated"
        )
    spec_ref = spec_refs[0]
    if "://" in spec_ref.uri:
        raise RuntimeError(
            "legacy matrix admission requires a local, snapshot-verifiable experiment spec"
        )
    root = Path(admission_controller.workspace_root).resolve()
    path = root / spec_ref.uri
    payload = snapshot_input_artifacts(admission_controller, admission_decision, (path,))[path]
    if len(payload) > 2_000_000:
        raise RuntimeError("admitted experiment spec is too large to inspect safely")
    if not payload.lstrip().startswith(b"{"):
        raise RuntimeError("admitted experiment spec is not an inspectable JSON object")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("admitted experiment spec is malformed JSON") from exc
    if not isinstance(value, dict):
        raise RuntimeError("admitted experiment spec must be a JSON object")
    if value.get("schema_version") == "round6-experiment-contract/u7r2":
        raise RuntimeError(
            "Round-6 U7r2 cannot execute through the resumable legacy matrix runner; "
            "use the compiler/registry/ledger executor after U8 and U9 successor admission"
        )


def _bind_training_authority(
    manifest: RunManifest,
    *,
    output_dir: Path,
    coverage_registry_paths,
    admission_decision,
) -> None:
    """Snapshot all protocol-declared training exposure bytes before paid execution."""

    from lab.qualification.health import (
        ExpectedPopulationProtocol,
        TrainingExposureInventory,
        authority_snapshot_name,
    )
    from lab.qualification.store import LocalAuthorityStore, atomic_write

    if manifest.expected_population_file is None:
        return
    if coverage_registry_paths is None:
        raise RuntimeError("qualified execution requires the pinned qualification authority store")
    protocol = ExpectedPopulationProtocol.model_validate_json(
        (output_dir / manifest.expected_population_file).read_bytes()
    )
    admitted_refs = {
        (item.uri, item.sha256, item.size_bytes)
        for item in admission_decision.request.input_artifacts
    }
    store = LocalAuthorityStore(Path(coverage_registry_paths.store_path))
    inventory_ref = protocol.training_exposure_inventory
    if (inventory_ref.uri, inventory_ref.sha256, inventory_ref.size_bytes) not in admitted_refs:
        raise RuntimeError("paid-run admission omits the training exposure inventory")
    inventory_bytes = store.get_bytes(inventory_ref)
    inventory = TrainingExposureInventory.model_validate_json(inventory_bytes)
    refs = [inventory_ref]
    for entry in inventory.entries:
        refs.extend(entry.corpus_manifests)
        refs.extend(entry.corpora)
        refs.extend(entry.semantic_ledgers)
    for ref in refs:
        if (ref.uri, ref.sha256, ref.size_bytes) not in admitted_refs:
            raise RuntimeError("paid-run admission omits protocol-declared training authority")
        payload = store.get_bytes(ref)
        path = output_dir / authority_snapshot_name(ref)
        if path.exists() and path.read_bytes() != payload:
            raise RuntimeError("run output contains divergent training authority bytes")
        if not path.exists():
            atomic_write(path, payload)
        manifest.add_artifact(path, output_dir)


def _resolve_template(name):
    """Frozen Family-1 templates first, then the NON-FROZEN lift-study generators (REV 4.2): the
    lift study runs through this same matrix driver but its instances live outside content_hash."""
    if name in templates.TEMPLATE_REGISTRY:
        return templates.TEMPLATE_REGISTRY[name]
    if name in LIFT_TEMPLATES:
        return LIFT_TEMPLATES[name]
    raise KeyError(
        f"unknown template {name!r}; "
        f"frozen={sorted(templates.TEMPLATE_REGISTRY)} lift={sorted(LIFT_TEMPLATES)}"
    )


def _bind_split(
    template,
    split: str | None,
    train_split: str | None = None,
    twin_design: str | None = None,
):
    """Bind the dev/holdout split at RESOLVE time (Round 2R): a functools.partial on the
    duck-typed template object, so the frozen `prepare_run(template, n, seed, ...)` call
    signature never changes. An unspecified split resolves to the template's `default_split`
    ("all" for round-1 lift templates — --resume back-compat; "dev" for E1). Requesting a split
    on a non-split-aware template (the frozen registry) is a hard error, not a silent no-op."""
    aware = getattr(template, "split_aware", False)
    effective = split if split is not None else getattr(template, "default_split", None)
    if effective is None:
        if train_split is not None or twin_design is not None:
            raise SystemExit(f"split/twin design on non-split-aware template {template.name!r}")
        return template  # frozen template, no split requested: untouched
    if not aware:
        raise SystemExit(
            f"--split {effective!r} requested but template {template.name!r} is not split-aware "
            f"(only lift-study generators accept a split)"
        )
    kwargs = {"split": effective}
    if train_split is not None:
        kwargs["train_split"] = train_split
    if twin_design is not None:
        if not getattr(template, "twin_design_aware", False):
            raise SystemExit(f"twin_design on unsupported template {template.name!r}")
        kwargs["twin_design"] = twin_design
    gen = functools.partial(template.generate, **kwargs)
    return SimpleNamespace(
        name=template.name,
        template_id=template.template_id,
        generate=gen,
        split_aware=True,
        default_split=effective,
        train_split=train_split,
        twin_design=twin_design,
    )


# Per-rollout caps. Single-event tasks (vote_lookup) submit in ~3 ours turns, but the lift study's
# WINDOW tasks (member_summary / pairwise) retrieve a large record set then run_python to tally it,
# so ours needs real headroom too (the n=1 cost probe truncated ours at 10 turns mid-tally). Both
# arms now compute (REV 4.3), so ours and web get the same turn cap. A truncated chain classifies
# as `errored` (truncation is NOT a wrong answer); the $ budget + timeout bound cost/latency too.
# PROVISIONAL pilot values — frozen into the pre-registration after the post-run_python re-probe.
# The n=6 pilot showed opus x web TIMED OUT 67% on the HONEST WebSearch+fetch_url path at 180s, so
# web accuracy is CONFOUNDED with the wall clock -> raise the web timeout/turns so the baseline gets
# a fair shot, and lift the budget so a longer honest run is not budget-truncated (a new confound).
_MAX_TURNS = 20  # ours (window retrieve + run_python tally)
_MAX_TURNS_WEB = 30  # web (multi-search WebSearch -> fetch_url -> run_python honest path)
_MAX_BUDGET_USD = 3.5  # headroom over the $1.33 opus x web observed at 180s
# REV 4.7: 300 -> 450 for BOTH surfaces (parity). briefdev0 evidence: sonnet_ours mean 277s rode
# the 300s cap and every dev loss was a timeout -- a cap artifact, not capability.
_TIMEOUT_S = 450.0

_BUCKETS = ("correct", "hallucination", "over_refusal", "format_fail", "errored")
_TAG = {
    "correct": "acc",
    "hallucination": "halluc",
    "over_refusal": "over_ref",
    "format_fail": "fmt_fail",
    "errored": "err",
}


def classify(subscores: dict, errored: bool, *, is_refusal: bool = False) -> str:
    """The closed-match trust partition over one item, derived purely from the frozen
    Verdict.subscores (+ the errored flag). EXHAUSTIVE + mutually exclusive; RAISES on a subscore
    state that build_verdict cannot produce (so a future None-returning grader can never silently
    land in the trust-fatal `hallucination` bucket).

    Round 5 (D12, found by the r5smoke0 crash): REFUSAL twins flow through this partition too
    (the round-4 answerable-only draw meant it never saw one). For a twin the decision IS the
    answer: decision_correct==1 -> correct (a correct refusal has no answer_correct to consult);
    decision_correct==0 -> hallucination (fabricated an answer for a nonexistent entity — the
    trust-fatal bucket, NOT over_refusal, which means the opposite mistake)."""
    if errored:
        return "errored"  # P11: an SDK crash / budget-or-turn truncation — NOT a trust failure
    fv = subscores["format_valid"]
    if fv == 0.0:
        return "format_fail"  # never-submitted / non-canonical
    dc = subscores["decision_correct"]
    if dc is None:
        raise AssertionError("format_valid==1 must imply decision_correct present")
    if is_refusal:
        return "correct" if dc == 1.0 else "hallucination"
    if dc == 0.0:
        return "over_refusal"  # refused an answerable item
    ac = subscores["answer_correct"]
    if ac is None:
        raise AssertionError(
            "format_valid==1 & decision_correct==1 must imply answer_correct present"
        )
    return "correct" if ac == 1.0 else "hallucination"  # confident-correct vs confident-WRONG


def _partition_by_kind(instances) -> dict[str, list]:
    """Split the answerable instances by `params["kind"]` (the matrix axis). A template without a
    kind (vote_lookup) collapses to a single "all" bucket — so pass 1 is unchanged."""
    by_kind: dict[str, list] = {}
    for inst in instances:
        by_kind.setdefault(inst.params.get("kind", "all"), []).append(inst)
    return by_kind


def _count_done(cell_files, prefix: str) -> int:
    """Resume rep-count for one cell. The char AFTER the prefix must be a timestamp digit —
    a bare string-prefix count let a BASE arm count its adapter-tagged sibling's files
    (`…psgc-v1-<hash8>_` is a string prefix of `…psgc-v1-<hash8>_r5sft0-ep2_…`) and silently
    skip pre-registered paid reps (seam audit H1, 2026-07-09). Adapter/config tags start
    with letters; timestamps with the year digit — the discriminator is total."""
    return sum(
        1
        for f in cell_files
        if f.startswith(prefix) and len(f) > len(prefix) and f[len(prefix)].isdigit()
    )


def _count_complete_reps(manifest, prefix: str, expected_rows: int, output_dir: Path) -> int:
    """Count only complete, manifest-bound cells; interrupted paid cells never auto-retry."""
    names = [
        name
        for name in manifest.cell_files
        if name.startswith(prefix) and len(name) > len(prefix) and name[len(prefix)].isdigit()
    ]
    for name in names:
        rows = [
            line
            for line in (output_dir / name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if len(rows) != expected_rows:
            raise RuntimeError(
                f"interrupted paid cell {name!r} has {len(rows)}/{expected_rows} rows; "
                "its spend is preserved but this run_id cannot silently retry it"
            )
    return len(names)


def _draw_cells(all_instances, include_twins: bool) -> dict[str, list]:
    """Round 5 (plan D12): the cell draw, twin-inclusive on request. Round 4's gap: the draw
    was answerable-only, so gate arms measured refusal behavior NOWHERE and twins had to be
    supplemented post-hoc (a documented machinery deviation). include_twins=True adds the
    refusal twins as their own 'twin' pseudo-kind cell (distinct resume prefix; the analysis
    keys refusal-correctness off is_refusal rows). Default False = byte-compatible resume for
    every pre-round-5 manifest."""
    by_kind = _partition_by_kind([i for i in all_instances if not i.is_refusal])
    if include_twins:
        assert "twin" not in by_kind, "params kind 'twin' collides with the reserved twin cell"
        twins = [i for i in all_instances if i.is_refusal]
        if twins:
            by_kind["twin"] = twins
    return by_kind


def _cell_tag(model: str, surface: str, kind: str, harness_config=None, adapter_id=None) -> str:
    """The cell-file name/RESUME-prefix core. Round 3: a harness-config'd cell appends
    `{config_id}-{hash8}` (hash8 disambiguates same-id param tweaks) so a paired baseline-vs-
    candidate run under ONE run_id keeps its arms' files — and their resume prefix counts —
    separate. config_id charset [a-z0-9-] is construction-enforced ('_' is the field separator
    here). No config (pre-round-3 invocation) -> the exact historical name, byte-compatible."""
    tag = f"{model}_{surface}_{kind}"
    if harness_config is not None:
        tag += f"_{harness_config.config_id}-{config_hash(harness_config)[:8]}"
    if adapter_id is not None:
        # Round 4: the adapter joins the tag so a before/after --resume can never cross-skip
        # reps between the base and trained arms. Charset construction-enforced (no '_').
        if not _CELL_TAG_SAFE.match(adapter_id):
            raise ValueError(
                f"adapter_id {adapter_id!r} not cell-tag-safe ({_CELL_TAG_SAFE.pattern})"
            )
        tag += f"_{adapter_id}"
    return tag


def _template_slug(instances) -> str:
    """Short filename-safe template discriminator (e.g. 'member_briefing5_118house.') derived
    from the cell's instances; empty for an empty cell (degenerate, never resumed)."""
    if not instances:
        return ""
    return instances[0].template_id.split(".")[-1] + "."


class CellApparatusStopError(RuntimeError):
    """A persisted partial cell that must enter the manifest before the run aborts."""

    def __init__(self, message: str, out_path: Path):
        super().__init__(message)
        self.out_path = out_path


def _run_cell(
    model: str,
    surface: str,
    kind: str,
    instances,
    ctx,
    seed: int,
    output_dir: Path,
    run_id=None,
    harness_config=None,
    timeout_s=None,
    adapter_path=None,
    adapter_id=None,
    max_spend_usd=None,
    spend_meter=None,
    admission_controller=None,
    admission_decision=None,
    out_path: Path | None = None,
    checkpoint_cell=None,
    checkpoint_artifact=None,
    repeat_index: int = 0,
    spend_reserve_fn=None,
    spend_commit_fn=None,
    coverage_registry_paths=None,
) -> dict:
    """Run one (model, surface, kind[, harness_config][, adapter]) cell over the kind's answerable
    instances. Fresh solver + guaranteed close() (disposes the asyncpg pool on its Runner's loop).
    The web arm gets a higher turn cap (PR-5). Additively accumulates a per-switcher bucket
    breakdown (the cluster check) — the classify->Counter core is unchanged; `by_switcher` is an
    extra dict, keyed off the trace.

    Round 4 solver factory (a simple branch, deliberately not a registry): a model key in
    _OPENMODEL_IDS routes to the Tinker-sampling OpenModelSolver (surface 'ours' only; the web
    arm is a Claude-tooling construct); anything else is the AgentSolver path, byte-unchanged."""
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    if model in _OPENMODEL_IDS:
        if surface != "ours":
            raise ValueError(f"open-model cells are surface='ours' only (got {surface!r})")
        from lab.openmodel_driver import OpenModelSolver

        tinker_id, ctx_limit, prefill, sample = _OPENMODEL_IDS[model]
        solver = OpenModelSolver(
            model=tinker_id,
            adapter_path=adapter_path,
            adapter_id=adapter_id,
            context_limit=ctx_limit,
            max_turns=_MAX_TURNS,
            timeout_s=timeout_s if timeout_s is not None else _TIMEOUT_S,
            max_spend_usd=max_spend_usd,
            spend_meter=spend_meter,
            prefill_per_mtok=prefill,
            sample_per_mtok=sample,
            harness_config=harness_config,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            spend_reserve_fn=spend_reserve_fn,
            spend_commit_fn=spend_commit_fn,
        )
    else:
        solver = AgentSolver(
            model=_MODEL_IDS[model],
            backend="agent-sdk",
            surface=surface,
            max_turns=_MAX_TURNS_WEB if surface == "web" else _MAX_TURNS,
            max_budget_usd=_MAX_BUDGET_USD,
            # screen-scoped override (Round 3 iteration 2+: 600s both arms so a post-rejection
            # retry has room to land); None -> the REV 4.7 default. Recorded in manifest params.
            timeout_s=timeout_s if timeout_s is not None else _TIMEOUT_S,
            harness_config=harness_config,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
    counts: Counter = Counter()
    by_switcher: dict[str, Counter] = {}  # switcher_name -> bucket counts (mandatory breakdown)
    retrieved = 0
    latencies: list[float] = []
    costs: list[float] = []
    subtypes: Counter = Counter()
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
    tag = f"{run_id}_" if run_id else ""  # run-id tag -> the manifest groups a run's cell files
    # Round 4 fix: the TEMPLATE SLUG joins the filename — two templates sharing kind "all" under
    # one run_id had IDENTICAL resume prefixes, so template 2's cells counted template 1's files
    # as already-done and silently skipped (hit by r4cal0; multi-template one-run_id was never
    # exercised before — pre45ms/pre45pw used per-template run_ids). New-run naming only; old
    # manifests are non-resumable regardless (the round-4 _MODULE_HASH_FILES growth).
    slug = _template_slug(instances)
    cell = _cell_tag(model, surface, kind, harness_config, adapter_id)
    out_path = out_path or output_dir / f"ablation_{tag}{slug}{cell}_{ts}.jsonl"
    sidecar_path = output_dir / f"message_stream_{out_path.stem}.jsonl"
    if checkpoint_artifact is not None:
        sidecar_path.touch(exist_ok=True)
        checkpoint_artifact(sidecar_path)

    def checkpoint_latest_row() -> None:
        if checkpoint_cell is not None:
            checkpoint_cell(out_path)
        if checkpoint_artifact is None:
            return
        from lab.qualification.canonical import sha256_bytes
        from lab.qualification.health import MessageStreamSidecarRow
        from lab.trace import TraceRecord

        lines = normalized_file_bytes(out_path).splitlines()
        if not lines:
            return
        row_payload = lines[-1]
        record = TraceRecord.model_validate_json(row_payload)
        stream = (solver.trace_extras or {}).get("message_stream")
        if record.message_stream_sha256 is None:
            return
        if not isinstance(stream, list):
            raise RuntimeError("qualified trace message stream is absent at persistence")
        sidecar = MessageStreamSidecarRow(
            run_id=run_id,
            template_id=record.template_id,
            instance_id=record.instance_id,
            rep=repeat_index,
            terminal_result_subtype=(solver.trace_extras or {}).get("result_subtype"),
            trace_row_sha256=sha256_bytes(row_payload),
            message_stream_sha256=record.message_stream_sha256,
            message_stream=stream,
        )
        with open(sidecar_path, "ab") as sidecar_file:
            sidecar_file.write(sidecar.canonical_bytes())
            sidecar_file.flush()
            os.fsync(sidecar_file.fileno())
        checkpoint_artifact(sidecar_path)

    try:
        with open(out_path, "a", encoding="utf-8") as fh:
            try:
                iterator = solve_grade_write(
                    instances,
                    [solver],
                    ctx,
                    seed,
                    fh,
                    admission_controller=admission_controller,
                    admission_decision=admission_decision,
                    admission_purpose=AdmissionPurpose.PAID_EVALUATION,
                    coverage_registry_paths=coverage_registry_paths,
                )
                for _s, inst, verdict in iterator:
                    fh.flush()
                    os.fsync(fh.fileno())
                    checkpoint_latest_row()
                    # This instance's diagnostic row (just appended by solve).
                    h = solver.history[-1]
                    x = solver.trace_extras or {}
                    typed_outcome = x.get("outcome")
                    if typed_outcome is not None:
                        from lab.qualification.models import OutcomeKind
                        from lab.qualification.outcomes import typed_outcome_for_row

                        typed_outcome = typed_outcome_for_row({"outcome": typed_outcome})
                        if typed_outcome.kind in {
                            OutcomeKind.TOOL_FAILURE,
                            OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
                            OutcomeKind.APPARATUS_FAILURE,
                        }:
                            bucket = "errored"
                        else:
                            bucket = None
                    else:
                        bucket = None
                    if x.get("result_subtype") == "agent_error_unclassified":
                        raise CellApparatusStopError(
                            f"UNCLASSIFIED AGENT ERROR persisted for {inst.instance_id} "
                            f"in {out_path}: "
                            f"{x.get('raw')}; classify explicitly before resuming",
                            out_path,
                        )
                    # A sandbox APPARATUS failure is EXCLUDED, not a trust outcome: route it
                    # to the errored bucket instead of letting classify() score the agent's
                    # downstream refusal/guess as a real miss (panel blocker; subtype stays visible
                    # in result_subtypes below).
                    if bucket == "errored":
                        pass
                    elif x.get("result_subtype") in ("sandbox_infra", "agent_infra"):
                        bucket = "errored"  # apparatus failure (sandbox / SDK / credit) -> excluded
                    else:
                        # Round 3 grade-on-answer: a SALVAGED exhaustion row carries the agent-error
                        # marker in raw (h["errored"]) but a GRADED answer (format_valid==1.0) — it
                        # buckets by its grade, never as errored (the subtype stays
                        # visible below).
                        # Pre-round-3 rows are unaffected: their non-success rows are all NO_ANSWER
                        # (format_valid==0.0), so the errored flag passes through unchanged.
                        graded = verdict.subscores["format_valid"] == 1.0
                        bucket = classify(
                            verdict.subscores,
                            h["errored"] and not graded,
                            is_refusal=getattr(inst, "is_refusal", False),
                        )
                    counts[bucket] += 1
                    sw = inst.params.get("switcher_name")
                    if sw is not None:
                        by_switcher.setdefault(sw, Counter())[bucket] += 1
                    retrieved += int(h["retrieved"])
                    latencies.append((x.get("latency_ms") or 0.0) / 1000.0)
                    if x.get("cost") is not None:
                        costs.append(x["cost"])
                    if x.get("result_subtype"):
                        subtypes[x["result_subtype"]] += 1
            except TypedEvaluationIncidentError as exc:
                fh.flush()
                os.fsync(fh.fileno())
                checkpoint_latest_row()
                raise CellApparatusStopError(str(exc), out_path) from exc
    finally:
        solver.close()
    n = sum(counts.values())
    return {
        "model": model,
        "surface": surface,
        "kind": kind,
        # Round 3 arm identity (None/absent for pre-round-3 style invocations). NB: the print
        # summary (_agg) pools across configs by design — the paired screen reads the jsonl rows
        # (policy-attributed) via lift_analysis, never these console records.
        "config_id": harness_config.config_id if harness_config is not None else None,
        "config_hash": config_hash(harness_config) if harness_config is not None else None,
        "out_path": str(out_path),  # the manifest enumerates a run's cell files from this
        "n": n,
        "counts": dict(counts),
        "rates": {b: (counts[b] / n if n else 0.0) for b in _BUCKETS},
        "by_switcher": {k: dict(v) for k, v in by_switcher.items()},
        "retrieved_rate": retrieved / n if n else 0.0,
        "mean_latency_s": sum(latencies) / len(latencies) if latencies else 0.0,
        "mean_cost": sum(costs) / len(costs) if costs else None,  # may be None under subscription
        "result_subtypes": dict(subtypes),
    }


def _fmt_pct(x: float) -> str:
    return f"{100 * x:4.0f}%"


def _structural_overlap_preflight(
    all_instances,
    *,
    run_id,
    template_id,
    manifest,
    output_dir,
    expected_signature=None,
    admission_controller=None,
    admission_decision=None,
):
    """Persist pass/fail evidence before any model cell can start."""
    if not run_id or manifest is None:
        raise RuntimeError("structural_overlap_gate requires a run_id and persisted manifest")
    from lab.experiments.structural_overlap_audit import enforce_instance_overlap_gate

    slug = template_id.replace(".", "-")
    report_path = output_dir / f"structural_overlap_{run_id}_{slug}.json"
    reports = manifest.params.setdefault("structural_overlap_reports", {})
    entry = reports.setdefault(template_id, {})
    entry.update({"path": report_path.name, "status": "pending"})
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    manifest.save(output_dir)
    try:
        report = enforce_instance_overlap_gate(
            all_instances,
            source=f"{run_id}:{template_id}",
            report_path=report_path,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            admission_purpose=AdmissionPurpose.PAID_EVALUATION,
        )
    except RuntimeError:
        entry.update(
            {
                "status": "fail",
                "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
            }
        )
        enforce_admission(
            admission_controller,
            admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        manifest.save(output_dir)
        raise
    entry.update(
        {
            "status": "pass",
            "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
            "candidate_signature_sha256": report["candidate_signature_sha256"],
        }
    )
    if (
        expected_signature is not None
        and report["candidate_signature_sha256"] != expected_signature
    ):
        entry.update(
            {
                "status": "fail-candidate-signature",
                "expected_candidate_signature_sha256": expected_signature,
            }
        )
        enforce_admission(
            admission_controller,
            admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        manifest.save(output_dir)
        raise RuntimeError(
            f"CANDIDATE SIGNATURE STOP for {template_id}: regenerated "
            f"{report['candidate_signature_sha256']} != frozen {expected_signature}"
        )
    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    manifest.save(output_dir)
    return report


def _resume_openmodel_tokens(
    manifest, *, model_id: str, adapter_id: str | None, output_dir: Path
) -> tuple[int, int]:
    """Reconstruct one model+adapter arm's paid sampling ledger from persisted rows."""
    model_label = next(
        (
            label
            for label, (candidate, _ctx, _prefill, _sample) in _OPENMODEL_IDS.items()
            if candidate == model_id
        ),
        None,
    )
    journal_name = (
        f"spend_{manifest.run_id}_{model_label}_{adapter_id or 'base'}.jsonl"
        if model_label is not None and getattr(manifest, "run_id", None) is not None
        else None
    )
    artifact_hashes = dict(getattr(manifest, "artifact_file_hashes", ()))
    if journal_name is not None and journal_name in artifact_hashes:
        reservations = {}
        commits = {}
        for line in (output_dir / journal_name).read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("model") != model_id or event.get("adapter_id") != adapter_id:
                raise RuntimeError(f"spend journal identity moved in {journal_name}")
            event_id = event.get("reservation_id")
            if event.get("event") == "reserve":
                if event_id in reservations:
                    raise RuntimeError(f"duplicate spend reservation {event_id}")
                reservations[event_id] = event
            elif event.get("event") == "commit":
                if event_id in commits:
                    raise RuntimeError(f"duplicate spend commit {event_id}")
                commits[event_id] = event
            else:
                raise RuntimeError(f"invalid spend journal event in {journal_name}")
        if set(commits) - set(reservations):
            raise RuntimeError(f"spend journal commits lack reservations in {journal_name}")
        prefill = sum(int(event["prompt_tokens"]) for event in reservations.values())
        sampled = sum(
            int(commits[event_id]["sampled_tokens"])
            if event_id in commits
            else int(event["max_new_tokens"])
            for event_id, event in reservations.items()
        )
        return prefill, sampled
    if len(manifest.cell_files) != len(set(manifest.cell_files)):
        raise RuntimeError("manifest contains duplicate cell_files; spend reconstruction ambiguous")
    prefill = sampled = 0
    for name in manifest.cell_files:
        path = output_dir / name
        if not path.is_file():
            raise FileNotFoundError(path)
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            policy = row.get("policy") or {}
            if (
                policy.get("backend") != "tinker"
                or policy.get("model") != model_id
                or policy.get("adapter_id") != adapter_id
            ):
                continue
            inp, out = row.get("input_tokens"), row.get("output_tokens")
            if (
                isinstance(inp, bool)
                or not isinstance(inp, int)
                or isinstance(out, bool)
                or not isinstance(out, int)
                or inp < 0
                or out < 0
            ):
                raise RuntimeError(
                    f"cannot reconstruct spend from {name}/{row.get('instance_id')}: "
                    f"input_tokens={inp!r}, output_tokens={out!r}"
                )
            prefill += inp
            sampled += out
    return prefill, sampled


def _spend_journal_callbacks(
    manifest,
    *,
    model: str,
    adapter_id: str | None,
    output_dir: Path,
    admission_controller,
    admission_decision,
):
    """Durably reserve worst-case tokens before each provider request, then commit actuals."""
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    journal_path = output_dir / f"spend_{manifest.run_id}_{model}_{adapter_id or 'base'}.jsonl"
    if journal_path.name not in dict(manifest.artifact_file_hashes):
        enforce_admission(
            admission_controller,
            admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        journal_path.touch(exist_ok=True)
        manifest.add_artifact(journal_path, output_dir)

    def append_event(event):
        enforce_admission(
            admission_controller,
            admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        with open(journal_path, "a", encoding="utf-8") as journal:
            journal.write(json.dumps(event, sort_keys=True) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
        manifest.add_artifact(journal_path, output_dir)

    def reserve(prompt_tokens, max_new_tokens):
        reservation_id = uuid.uuid4().hex
        append_event(
            {
                "event": "reserve",
                "reservation_id": reservation_id,
                "model": _OPENMODEL_IDS[model][0],
                "adapter_id": adapter_id,
                "prompt_tokens": prompt_tokens,
                "max_new_tokens": max_new_tokens,
            }
        )
        return reservation_id

    def commit(reservation_id, sampled_tokens):
        append_event(
            {
                "event": "commit",
                "reservation_id": reservation_id,
                "model": _OPENMODEL_IDS[model][0],
                "adapter_id": adapter_id,
                "sampled_tokens": sampled_tokens,
            }
        )

    return reserve, commit


def _arm_spend_meters(manifest, models, adapter_id, max_spend_usd, *, output_dir: Path):
    """One shared, resume-aware meter per open model for this adapter arm invocation."""
    from lab.openmodel_driver import SpendMeter

    meters = {}
    for model in models:
        if model not in _OPENMODEL_IDS:
            continue
        model_id, _ctx, prefill_rate, sample_rate = _OPENMODEL_IDS[model]
        prefill, sampled = _resume_openmodel_tokens(
            manifest, model_id=model_id, adapter_id=adapter_id, output_dir=output_dir
        )
        arm_key = f"{model}|{adapter_id or 'base'}"
        prior_preflight = (manifest.params.get("sampling_preflights") or {}).get(arm_key)
        journal_name = (
            f"spend_{manifest.run_id}_{model}_{adapter_id or 'base'}.jsonl"
            if getattr(manifest, "run_id", None) is not None
            else None
        )
        journal_bound = journal_name in dict(getattr(manifest, "artifact_file_hashes", ()))
        if journal_bound:
            journal_path = output_dir / journal_name
            current_digest = hashlib.sha256(
                journal_path.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            if current_digest != dict(manifest.artifact_file_hashes)[journal_name]:
                # The append-only loader and _resume_openmodel_tokens have now validated the
                # durable WAL suffix. Advance the manifest checkpoint even when every matrix
                # cell was already complete and no later provider request will append again.
                manifest.add_artifact(journal_path, output_dir)
        if prior_preflight is not None and not journal_bound:
            if prior_preflight.get("status") != "pass":
                raise RuntimeError(f"cannot resume failed sampling preflight {arm_key}")
            prefill += int(prior_preflight["input_tokens"])
            sampled += int(prior_preflight["output_tokens"])
        meter = SpendMeter(
            prefill_rate,
            sample_rate,
            max_spend_usd,
            prefill_tokens=prefill,
            sampled_tokens=sampled,
        )
        if max_spend_usd is not None and meter.spent_usd > max_spend_usd:
            raise RuntimeError(
                f"resumed {model}/{adapter_id or 'base'} spend ${meter.spent_usd:.4f} already "
                f"exceeds cap ${max_spend_usd:.4f}"
            )
        meters[model] = meter
    return meters


def _sampling_preflight(
    manifest,
    *,
    model: str,
    adapter_path: str | None,
    adapter_id: str | None,
    meter,
    admission_controller=None,
    admission_decision=None,
    output_dir: Path,
    spend_reserve_fn=None,
    spend_commit_fn=None,
):
    """Run exactly once per model+adapter arm; persist result and charge the arm ledger."""
    from lab.openmodel_driver import preflight_tinker_sampling

    model_id = _OPENMODEL_IDS[model][0]
    key = f"{model}|{adapter_id or 'base'}"
    preflights = manifest.params.setdefault("sampling_preflights", {})
    prior = preflights.get(key)
    if prior is not None:
        if (
            prior.get("status") != "pass"
            or prior.get("model") != model_id
            or prior.get("adapter_path") != adapter_path
        ):
            raise RuntimeError(f"sampling preflight provenance mismatch for {key}: {prior}")
        return prior
    try:
        result = preflight_tinker_sampling(
            model=model_id,
            adapter_path=adapter_path,
            meter=meter,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            spend_reserve_fn=spend_reserve_fn,
            spend_commit_fn=spend_commit_fn,
        )
    except Exception as exc:
        preflights[key] = {
            "status": "fail",
            "model": model_id,
            "adapter_id": adapter_id,
            "adapter_path": adapter_path,
            "error_type": type(exc).__name__,
        }
        manifest.save(output_dir)
        raise
    preflights[key] = {
        "status": "pass",
        "model": model_id,
        "adapter_id": adapter_id,
        "adapter_path": adapter_path,
        **result,
    }
    manifest.save(output_dir)
    return preflights[key]


def _pre_sampling_candidate_gate(
    manifest,
    *,
    template_names,
    n,
    seed,
    split,
    train_split,
    twin_design,
    expected_candidate_signatures,
    run_id,
    output_dir,
    admission_controller=None,
    admission_decision=None,
):
    """Regenerate and bind the complete matrix before the first paid sampling call."""
    templates = [
        _bind_split(_resolve_template(name), split, train_split, twin_design)
        for name in template_names
    ]
    resolved_ids = {template.template_id for template in templates}
    if set(expected_candidate_signatures) != resolved_ids:
        raise RuntimeError(
            "frozen candidate signature map must exactly cover the matrix: "
            f"expected {sorted(resolved_ids)}, got {sorted(expected_candidate_signatures)}"
        )
    for template in templates:
        from lab.qualification.admission import AdmissionPurpose

        all_instances, ctx = prepare_run(
            template,
            n,
            seed,
            set(OPTION_BUCKETS),
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            admission_purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        manifest.params.setdefault("split_resolved", {})[template.template_id] = getattr(
            template, "default_split", None
        )
        manifest.params.setdefault("train_split_resolved", {})[template.template_id] = getattr(
            template, "train_split", None
        )
        manifest.stamp_hashes(ctx, output_dir)
        _structural_overlap_preflight(
            all_instances,
            run_id=run_id,
            template_id=template.template_id,
            manifest=manifest,
            output_dir=output_dir,
            expected_signature=expected_candidate_signatures[template.template_id],
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )


def _paid_run_sandbox_gate(manifest, *, output_dir: Path) -> None:
    """Require the pinned compute sandbox before even a one-token paid model probe."""
    infra = asyncio.run(ensure_sandbox_image())
    entry = {"status": "fail" if infra else "pass", "detail": infra}
    manifest.params["paid_run_sandbox_preflight"] = entry
    manifest.save(output_dir)
    if infra:
        raise RuntimeError(f"PAID RUN SANDBOX STOP before model sampling: {infra}")


def run_ablation(
    template_name,
    models,
    surfaces,
    n,
    seed,
    repeats,
    *,
    run_id=None,
    manifest=None,
    exclude=None,
    split=None,
    train_split=None,
    harness_configs=None,
    timeout_s=None,
    max_spend_usd=None,
    adapter_path=None,
    adapter_id=None,
    include_twins=False,
    structural_overlap_gate=False,
    twin_design=None,
    spend_meters=None,
    expected_candidate_signatures=None,
    admission_controller=None,
    admission_decision=None,
    coverage_registry_paths=None,
):
    """Run the full matrix on `template_name` and print the trust-weighted report. Returns the
    per-cell-run records. The switcher/control split is a MATRIX AXIS (kind), so the headline
    ours-vs-web delta is read on the SWITCHER subset, never averaged with the control.

    `run_id` tags each cell's output filename. `manifest` (a lab.manifest.RunManifest, optional) is
    stamped with this template's RunContext hashes (before the first cell) and gets each completed
    cell's path appended + re-persisted -> crash-safe provenance for run_matrix's multi-template.
    `exclude` is a set of "model:surface" cells to SKIP (e.g. {"opus:ours"} -- goal #2, not in the
    pre-registered 5-cell design).

    `harness_configs` (Round 3): a list of HarnessConfig arms run as an EXTRA matrix axis over the
    SAME in-memory instance list — the paired baseline-vs-candidate screen. One run_id spans all
    arms so stamp_hashes enforces dataset-fingerprint equality ACROSS arms (per-arm run_ids would
    let a mutating DB silently diverge the pair). None -> the single implicit-BASELINE axis with
    the exact pre-round-3 cell naming (byte-compatible resume).
    """
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    if admission_decision.request.run_id != run_id:
        raise RuntimeError(
            f"admission run_id {admission_decision.request.run_id!r} does not match "
            f"matrix run_id {run_id!r}"
        )
    output_dir = _production_output_dir(admission_controller, admission_decision)
    exclude = exclude or set()
    # Generate the answerable set ONCE and reuse across ALL cells + repeats (P10): so ours-vs-web
    # compares the SAME questions, and the repeats measure model variance, not sample variance.
    template = _bind_split(_resolve_template(template_name), split, train_split, twin_design)
    all_instances, ctx = prepare_run(
        template,
        n,
        seed,
        set(OPTION_BUCKETS),
        admission_controller=admission_controller,
        admission_decision=admission_decision,
        admission_purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    if manifest is not None:  # stamp the run's hashes before any cell (crash-safe provenance)
        # record the RESOLVED per-template split (a None CLI value can resolve to a template's
        # "dev" default) -- the leakage audit reads this, never the raw CLI knob.
        manifest.params.setdefault("split_resolved", {})[template.template_id] = getattr(
            template, "default_split", None
        )
        # Round 4: the orthogonal train/eval channel (the fail-closed audit reads this).
        manifest.params.setdefault("train_split_resolved", {})[template.template_id] = getattr(
            template, "train_split", None
        )
        manifest.stamp_hashes(ctx, output_dir)
    if structural_overlap_gate:
        _structural_overlap_preflight(
            all_instances,
            run_id=run_id,
            template_id=template.template_id,
            manifest=manifest,
            output_dir=output_dir,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            expected_signature=(expected_candidate_signatures or {}).get(template.template_id),
        )

    # SANDBOX PRE-FLIGHT: only after the zero-cost instance overlap gate, ensure the pinned
    # run_python image is present before any rollout. A lazy in-rollout pull would time out and
    # pollute cell 1; a failure here marks run_python calls as sandbox_infra.
    infra = asyncio.run(ensure_sandbox_image())
    if infra:
        print(f"  SANDBOX PRE-FLIGHT WARNING: {infra} -> run_python excluded (sandbox_infra)")
    else:
        print(f"  sandbox image ready: {_SANDBOX_IMAGE}")

    by_kind = _draw_cells(all_instances, include_twins)  # D12: twin-inclusive on request
    kinds = sorted(by_kind)  # e.g. ["control", "switcher"], or ["all"] for vote_lookup
    n_drawn = sum(len(v) for v in by_kind.values())
    split = ", ".join(f"{k}={len(by_kind[k])}" for k in kinds)
    n_cells = len(models) * len(surfaces) * len(kinds) * repeats
    n_rollouts = len(models) * len(surfaces) * n_drawn * repeats
    print(
        f"ABLATION pass 2 [{template.template_id}]: {n_drawn} drawn ({split}) "
        f"(seed={seed}); models={models} surfaces={surfaces} repeats={repeats}\n"
        f"  caps: max_turns={_MAX_TURNS}(ours)/{_MAX_TURNS_WEB}(web) "
        f"max_budget_usd=${_MAX_BUDGET_USD} timeout={_TIMEOUT_S}s | backend=agent-sdk\n"
        f"  envelope: ~{n_cells} cells / ~{n_rollouts} rollouts "
        f"(<= ${n_rollouts * _MAX_BUDGET_USD:.0f} hard cap; watch for a runaway web cell)\n"
    )

    runs: list[dict] = []
    configs = harness_configs if harness_configs else [None]
    for model in models:
        for surface in surfaces:
            for kind in kinds:
                if f"{model}:{surface}" in exclude:
                    continue  # a deselected cell (e.g. opus:ours = goal #2)
                for cfg in configs:
                    # RESUME: skip reps already on disk for this (run_id, model, surface, kind[,
                    # config]) -- an interrupted long run (machine sleep) re-launches with
                    # --resume and continues. The prefix INCLUDES the config tag: a paired run's
                    # arms must never count each other's files.
                    cell = _cell_tag(model, surface, kind, cfg, adapter_id)
                    slug = template.template_id.split(".")[-1] + "."
                    prefix = f"ablation_{run_id}_{slug}{cell}_" if run_id else None
                    done = (
                        _count_complete_reps(manifest, prefix, len(by_kind[kind]), output_dir)
                        if (manifest is not None and prefix)
                        else 0
                    )
                    clabel = f" {cfg.config_id:12}" if cfg is not None else ""
                    spend_reserve_fn = spend_commit_fn = None
                    if (
                        model in _OPENMODEL_IDS
                        and manifest is not None
                        and hasattr(manifest, "run_id")
                        and hasattr(manifest, "add_artifact")
                    ):
                        spend_reserve_fn, spend_commit_fn = _spend_journal_callbacks(
                            manifest,
                            model=model,
                            adapter_id=adapter_id,
                            output_dir=output_dir,
                            admission_controller=admission_controller,
                            admission_decision=admission_decision,
                        )

                    for rep in range(done, repeats):
                        tag = f"{run_id}_" if run_id else ""
                        if manifest is not None and getattr(
                            manifest, "expected_population_sha256", None
                        ):
                            # U6 hard-population health requires every input filename to be
                            # declared before the first row.  Wall-clock suffixes make that
                            # impossible, so qualified runs use a deterministic repeat identity.
                            out_path = output_dir / (
                                f"ablation_{tag}{slug}{cell}_rep{rep:03d}.jsonl"
                            )
                        else:
                            ts = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
                            out_path = output_dir / f"ablation_{tag}{slug}{cell}_{ts}.jsonl"
                        if manifest is not None:
                            enforce_admission(
                                admission_controller,
                                admission_decision,
                                purpose=AdmissionPurpose.PAID_EVALUATION,
                            )
                            output_dir.mkdir(parents=True, exist_ok=True)
                            enforce_admission(
                                admission_controller,
                                admission_decision,
                                purpose=AdmissionPurpose.PAID_EVALUATION,
                            )
                            out_path.touch()
                            manifest.add_cell(out_path, output_dir)
                        try:
                            r = _run_cell(
                                model,
                                surface,
                                kind,
                                by_kind[kind],
                                ctx,
                                seed,
                                run_id=run_id,
                                harness_config=cfg,
                                timeout_s=timeout_s,
                                max_spend_usd=max_spend_usd,
                                adapter_path=adapter_path,
                                adapter_id=adapter_id,
                                spend_meter=(spend_meters or {}).get(model),
                                admission_controller=admission_controller,
                                admission_decision=admission_decision,
                                output_dir=output_dir,
                                out_path=out_path,
                                checkpoint_cell=(
                                    (lambda path: manifest.add_cell(path, output_dir))
                                    if manifest is not None
                                    else None
                                ),
                                checkpoint_artifact=(
                                    (lambda path: manifest.add_artifact(path, output_dir))
                                    if manifest is not None
                                    and getattr(manifest, "expected_population_sha256", None)
                                    is not None
                                    else None
                                ),
                                repeat_index=rep,
                                spend_reserve_fn=spend_reserve_fn,
                                spend_commit_fn=spend_commit_fn,
                                coverage_registry_paths=coverage_registry_paths,
                            )
                        except CellApparatusStopError as exc:
                            if manifest is not None:
                                manifest.add_cell(exc.out_path, output_dir)
                            raise
                        runs.append(r)
                        if manifest is not None:
                            manifest.add_cell(Path(r["out_path"]), output_dir)
                        cost_str = "n/a" if r["mean_cost"] is None else f"${r['mean_cost']:.2f}"
                        rr = r["rates"]
                        print(
                            f"  [{model:7} {surface:4} {kind:8}{clabel} rep{rep + 1}] "
                            f"acc={_fmt_pct(rr['correct'])} halluc={_fmt_pct(rr['hallucination'])} "
                            f"over_ref={_fmt_pct(rr['over_refusal'])} "
                            f"fmt_fail={_fmt_pct(rr['format_fail'])} "
                            f"err={_fmt_pct(rr['errored'])} retr={_fmt_pct(r['retrieved_rate'])} "
                            f"lat={r['mean_latency_s']:.0f}s cost={cost_str}"
                        )
    _print_summary(runs, models, surfaces, kinds)
    return runs


def run_matrix(
    template_names,
    models,
    surfaces,
    n,
    seed,
    repeats,
    *,
    run_id,
    prereg_sha=None,
    exclude=None,
    resume=False,
    split=None,
    train_split=None,
    harness_configs=None,
    timeout_s=None,
    max_spend_usd=None,
    adapter_path=None,
    adapter_id=None,
    include_twins=False,
    structural_overlap_gate=False,
    twin_design=None,
    expected_candidate_signatures=None,
    sampling_preflight=False,
    planned_template_names=None,
    admission_controller=None,
    admission_decision=None,
    expected_population_path: Path | None = None,
    coverage_registry_paths=None,
):
    """Run the matrix over MULTIPLE templates under ONE run_id, writing a single CRASH-SAFE manifest
    (params + seed + prereg_sha persisted before any cell; each cell file appended as it completes).
    Loops the validated single-template run_ablation per template (preserving its per-template
    summary + the SANDBOX pre-flight). The manifest is what lift_analysis reads to find a run's
    files deterministically. `resume=True` LOADS an existing manifest and continues (run_ablation
    skips reps already recorded) -- so an interrupted long run re-launches and picks up where it
    stopped. Returns the concatenated per-cell records."""
    from lab.qualification.admission import (
        AdmissionPurpose,
        enforce_admission,
        enforce_runtime_components,
    )
    from lab.qualification.models import ComponentKind

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    planned_template_names = list(planned_template_names or template_names)
    if not set(template_names).issubset(planned_template_names):
        raise RuntimeError("execution templates must be a subset of planned_template_names")
    planned_templates = [_resolve_template(name) for name in planned_template_names]
    actual_backends = {"tinker" if model in _OPENMODEL_IDS else "agent-sdk" for model in models}
    actual_components = {
        ComponentKind.TASK: {template.template_id for template in planned_templates},
        ComponentKind.SUBMISSION_SCHEMA: {template.template_id for template in planned_templates},
        ComponentKind.BACKEND: actual_backends,
        ComponentKind.TOOL_SURFACE: set(surfaces),
        ComponentKind.HARNESS_CONFIG: {
            config.config_id for config in (harness_configs or [BASELINE])
        },
        ComponentKind.MODEL: {
            _OPENMODEL_IDS[model][0] if model in _OPENMODEL_IDS else _MODEL_IDS[model]
            for model in models
        },
        **({ComponentKind.MODEL_ADAPTER: {adapter_id}} if adapter_id is not None else {}),
    }
    admission_decision = enforce_runtime_components(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
        actual=actual_components,
    )
    _reject_round6_on_legacy_matrix_runner(admission_controller, admission_decision)
    # seam-audit H2: a REGISTERED adapter_id must point at its registered weights — the
    # id names the arm in cell tags, rows, and analyses; the path selects what actually
    # runs. Unregistered ids (checkpoint probes on fresh lineages) pass with a shape check.
    if adapter_id is not None:
        from lab.experiments.arm_registry import ADAPTERS  # lazy: avoid import cycles

        if adapter_id in ADAPTERS:
            expected = ADAPTERS[adapter_id]["tinker_path"]
            if adapter_path != expected:
                raise RuntimeError(
                    f"adapter_id {adapter_id!r} is registered to {expected!r} but "
                    f"adapter_path={adapter_path!r} — refusing a mislabeled arm"
                )
        elif not (adapter_path or "").endswith(f"/{adapter_id}"):
            raise RuntimeError(
                f"unregistered adapter_id {adapter_id!r} does not match its path tail "
                f"({adapter_path!r}) — transposed argv? Refusing."
            )
    if admission_decision.request.run_id != run_id:
        raise RuntimeError(
            f"admission run_id {admission_decision.request.run_id!r} does not match "
            f"matrix run_id {run_id!r}"
        )
    output_dir = _production_output_dir(admission_controller, admission_decision)
    if sampling_preflight and (not structural_overlap_gate or not expected_candidate_signatures):
        raise RuntimeError(
            "paid sampling_preflight requires the structural overlap gate and frozen "
            "candidate signatures"
        )
    run_spec = {
        "templates": planned_template_names,
        "models": models,
        "surfaces": surfaces,
        "n": n,
        "repeats": repeats,
        "include_twins": include_twins,
        "max_turns": _MAX_TURNS,
        "max_turns_web": _MAX_TURNS_WEB,
        "max_budget_usd": _MAX_BUDGET_USD,
        "timeout_s": timeout_s if timeout_s is not None else _TIMEOUT_S,
        "sandbox_image": _SANDBOX_IMAGE,
        "backend": "agent-sdk",
        "exclude": sorted(exclude or set()),
        "split": split,
        "train_split": train_split,
        "max_spend_usd": max_spend_usd,
        "adapter_id": adapter_id,
        "adapter_path": adapter_path,
        "structural_overlap_gate": bool(structural_overlap_gate),
        "twin_design": twin_design,
        "expected_candidate_signatures": expected_candidate_signatures or None,
        "sampling_preflight": bool(sampling_preflight),
        "spend_scope": "model_adapter_arm_resume_reconstructed",
        "harness_configs": [
            {"config_id": c.config_id, "config_hash": config_hash(c)}
            for c in (harness_configs or [])
        ],
    }
    manifest = None
    if resume:
        try:
            from lab.qualification.resume import load_appendable_manifest

            manifest = load_appendable_manifest(
                run_id,
                output_dir,
                appendable_artifact_prefixes=("spend_",),
            )
            print(f"  RESUME run {run_id!r}: {len(manifest.cell_files)} cells already done")
        except FileNotFoundError:
            print(f"  RESUME requested but no manifest for {run_id!r}; starting fresh")
    if manifest is not None:
        from lab.qualification.models import ExecutionMode

        if (
            manifest.execution_mode != ExecutionMode.PRODUCTION
            or not manifest.qualification_record_hashes
            or manifest.experiment_spec_hash is None
            or manifest.resolved_qualification_closure_hash is None
            or manifest.qualification_authority_binding_hash is None
        ):
            raise RuntimeError(
                "production resume refuses an authority-neutral or incomplete historical manifest"
            )
        stored_overlap_gate = bool(manifest.params.get("structural_overlap_gate", False))
        if stored_overlap_gate != bool(structural_overlap_gate):
            raise RuntimeError(
                f"run {run_id!r}: structural_overlap_gate changed across resume "
                f"({stored_overlap_gate} -> {bool(structural_overlap_gate)}); start a fresh run_id"
            )
        if manifest.params.get("twin_design") != twin_design:
            raise RuntimeError(
                f"run {run_id!r}: twin_design changed across resume "
                f"({manifest.params.get('twin_design')!r} -> {twin_design!r}); start a fresh run_id"
            )
        if manifest.params.get("expected_candidate_signatures") != (
            expected_candidate_signatures or None
        ):
            raise RuntimeError(
                f"run {run_id!r}: expected candidate signatures changed across resume; "
                f"start a fresh run_id"
            )
        if bool(manifest.params.get("sampling_preflight", False)) != bool(sampling_preflight):
            raise RuntimeError(
                f"run {run_id!r}: sampling_preflight changed across resume; start a fresh run_id"
            )
        moved = {
            key: (manifest.params.get(key), value)
            for key, value in run_spec.items()
            if manifest.params.get(key) != value
        }
        if moved or manifest.rollout_seed != seed or manifest.prereg_doc_sha != prereg_sha:
            raise RuntimeError(
                f"run {run_id!r}: frozen matrix spec moved across resume: "
                f"fields={moved}, seed={manifest.rollout_seed}->{seed}, "
                f"prereg={manifest.prereg_doc_sha!r}->{prereg_sha!r}"
            )
    if manifest is None:
        manifest = RunManifest(
            run_id=run_id,
            params=run_spec,
            rollout_seed=seed,
            prereg_doc_sha=prereg_sha,
        )
    manifest.bind_admission(admission_controller, admission_decision, output_dir)
    if expected_population_path is not None:
        from lab.qualification.canonical import sha256_bytes
        from lab.qualification.store import atomic_write

        source_path = Path(expected_population_path).resolve()
        if admission_controller is None or not hasattr(admission_controller, "workspace_root"):
            raise RuntimeError("expected population requires workspace-bound admission authority")
        workspace_root = Path(admission_controller.workspace_root).resolve()
        try:
            source_uri = source_path.relative_to(workspace_root).as_posix()
        except ValueError as exc:
            raise RuntimeError("expected population escaped the admitted workspace") from exc
        protocol_payload = source_path.read_bytes()
        protocol_digest = sha256_bytes(protocol_payload)
        admitted_inputs = {
            (item.uri, item.sha256, item.size_bytes)
            for item in admission_decision.request.input_artifacts
        }
        allowed_identities = {
            (source_uri, protocol_digest, len(protocol_payload)),
            (
                f"cas://sha256/{protocol_digest}",
                protocol_digest,
                len(protocol_payload),
            ),
        }
        if admitted_inputs.isdisjoint(allowed_identities):
            raise RuntimeError("expected population is absent from paid-run admission inputs")
        bound_protocol = output_dir / source_path.name
        if bound_protocol.exists() and bound_protocol.read_bytes() != protocol_payload:
            raise RuntimeError("run output contains a divergent expected-population protocol")
        if not bound_protocol.exists():
            atomic_write(bound_protocol, protocol_payload)
        manifest.bind_expected_population(bound_protocol, output_dir)
        _bind_training_authority(
            manifest,
            output_dir=output_dir,
            coverage_registry_paths=coverage_registry_paths,
            admission_decision=admission_decision,
        )
    elif manifest.expected_population_sha256 is not None:
        raise RuntimeError("resume omitted the manifest-bound expected population")
    if sampling_preflight:
        _pre_sampling_candidate_gate(
            manifest,
            template_names=planned_template_names,
            n=n,
            seed=seed,
            split=split,
            train_split=train_split,
            twin_design=twin_design,
            expected_candidate_signatures=expected_candidate_signatures,
            run_id=run_id,
            output_dir=output_dir,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
        _paid_run_sandbox_gate(manifest, output_dir=output_dir)
    spend_journals = {
        model: _spend_journal_callbacks(
            manifest,
            model=model,
            adapter_id=adapter_id,
            output_dir=output_dir,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
        for model in models
        if model in _OPENMODEL_IDS
    }
    spend_meters = _arm_spend_meters(
        manifest, models, adapter_id, max_spend_usd, output_dir=output_dir
    )
    arm_caps = manifest.params.setdefault("arm_spend_caps_usd", {})
    for model in spend_meters:
        arm_key = f"{model}|{adapter_id or 'base'}"
        if arm_key in arm_caps and arm_caps[arm_key] != max_spend_usd:
            raise RuntimeError(
                f"run {run_id!r}: spend cap for {arm_key} changed "
                f"({arm_caps[arm_key]!r} -> {max_spend_usd!r})"
            )
        arm_caps[arm_key] = max_spend_usd
        arm_spec = {
            "model": _OPENMODEL_IDS[model][0],
            "adapter_id": adapter_id,
            "adapter_path": adapter_path,
        }
        declared_arms = manifest.params.setdefault("declared_arms", {})
        if arm_key in declared_arms and declared_arms[arm_key] != arm_spec:
            raise RuntimeError(
                f"run {run_id!r}: declared arm provenance moved for {arm_key}: "
                f"{declared_arms[arm_key]!r} -> {arm_spec!r}"
            )
        declared_arms[arm_key] = arm_spec
    manifest.save(output_dir)
    if sampling_preflight:
        for model, meter in spend_meters.items():
            spend_reserve_fn, spend_commit_fn = spend_journals[model]
            _sampling_preflight(
                manifest,
                model=model,
                adapter_path=adapter_path,
                adapter_id=adapter_id,
                meter=meter,
                admission_controller=admission_controller,
                admission_decision=admission_decision,
                output_dir=output_dir,
                spend_reserve_fn=spend_reserve_fn,
                spend_commit_fn=spend_commit_fn,
            )
    all_runs: list[dict] = []
    for name in template_names:
        all_runs += run_ablation(
            name,
            models,
            surfaces,
            n,
            seed,
            repeats,
            run_id=run_id,
            manifest=manifest,
            exclude=exclude,
            split=split,
            train_split=train_split,
            harness_configs=harness_configs,
            timeout_s=timeout_s,
            max_spend_usd=max_spend_usd,
            adapter_path=adapter_path,
            adapter_id=adapter_id,
            include_twins=include_twins,
            structural_overlap_gate=structural_overlap_gate,
            twin_design=twin_design,
            spend_meters=spend_meters,
            expected_candidate_signatures=expected_candidate_signatures,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
    print(
        f"\n  manifest: {RunManifest.path_for(run_id, output_dir)} "
        f"({len(manifest.cell_files)} cell files; executed {len(template_names)} of "
        f"{len(planned_template_names)} planned templates this invocation)"
    )
    return all_runs


def _agg(runs, model, surface, kind, rate):
    return [
        r["rates"][rate]
        for r in runs
        if r["model"] == model and r["surface"] == surface and r["kind"] == kind
    ]


def _delta(runs, model, kind, rate):
    """web-minus-ours mean for one (model, kind, rate), or None if either arm is absent. PURE —
    the headline number, tested on synthetic run records."""
    ours = _agg(runs, model, "ours", kind, rate)
    web = _agg(runs, model, "web", kind, rate)
    if not ours or not web:
        return None
    return sum(web) / len(web) - sum(ours) / len(ours)


def _aggregate_by_switcher(cells) -> dict[str, Counter]:
    """Merge the per-switcher bucket counts across a set of cells (e.g. all reps of one
    model×surface×switcher). PURE — the cluster check, tested on synthetic run records."""
    agg: dict[str, Counter] = {}
    for c in cells:
        for sw, bucket_counts in c.get("by_switcher", {}).items():
            agg.setdefault(sw, Counter()).update(bucket_counts)
    return agg


def _print_summary(runs, models, surfaces, kinds):
    print("\n=== TRUST-WEIGHTED SUMMARY (mean [min-max] over repeats) ===")
    print("  the moat lives in HALLUCINATION on the SWITCHER subset (confident-wrong)\n")
    headline = "switcher" if "switcher" in kinds else kinds[0]
    for model in models:
        print(f"  {model}:")
        for kind in kinds:
            for surface in surfaces:
                cells = [
                    r
                    for r in runs
                    if r["model"] == model and r["surface"] == surface and r["kind"] == kind
                ]
                if not cells:
                    continue
                parts = []
                for rate in ("correct", "hallucination", "over_refusal", "format_fail", "errored"):
                    vals = [c["rates"][rate] for c in cells]
                    m = sum(vals) / len(vals)
                    lo, hi = min(vals), max(vals)
                    parts.append(f"{_TAG[rate]}={_fmt_pct(m)} [{_fmt_pct(lo)}-{_fmt_pct(hi)}]")
                retr = [c["retrieved_rate"] for c in cells]
                parts.append(f"retr={_fmt_pct(sum(retr) / len(retr))}")
                print(f"    {kind:8} {surface:4}: " + "  ".join(parts))
        # headline ours-vs-web delta on the SWITCHER subset (where the moat is), never averaged in
        if "ours" in surfaces and "web" in surfaces:
            for rate, tag in (("correct", "acc"), ("hallucination", "halluc")):
                d = _delta(runs, model, headline, rate)
                if d is not None:
                    print(f"    delta(web-ours) {tag} [{headline}]: {100 * d:+.0f}pp")
    _print_switcher_breakdown(runs, models, surfaces)
    print(
        "\n  the SWITCHER halluc rate is the moat; the control should ~tie (web's current default "
        "is RIGHT there). A switcher gap WITHOUT control-parity => a confound, not a moat.\n"
        "  n_eff ~= the switcher CLUSTER count — READ TRACES + the per-switcher rows first."
    )


def _print_switcher_breakdown(runs, models, surfaces):
    """The cluster check: the switcher moat must not be one famous member. Per (model, surface),
    print each switcher's correct/halluc/total over the switcher cells."""
    if not any(r["kind"] == "switcher" for r in runs):
        return
    print("\n  --- per-switcher (cluster check: the moat must not be one famous switcher) ---")
    for model in models:
        for surface in surfaces:
            cells = [
                r
                for r in runs
                if r["model"] == model and r["surface"] == surface and r["kind"] == "switcher"
            ]
            if not cells:
                continue
            agg = _aggregate_by_switcher(cells)
            parts = []
            for sw in sorted(agg):
                c = agg[sw]
                label = sw.split(",")[0]  # "Rep. Amash, Justin [..]" -> "Rep. Amash"
                parts.append(f"{label}: {c.get('correct', 0)}c/{c.get('hallucination', 0)}h")
            print(f"    {model:7} {surface:4}: " + " | ".join(parts))


def main(argv=None) -> int:
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    p = argparse.ArgumentParser(description="Tool-surface moat ablation (pass 1/2)")
    # frozen (vote_lookup, member_party_at_vote, ...) or lift-study (lift_member_summary,
    # lift_pairwise — the harness-lift ablation, REV 4.2). Comma-separated for a multi-template run.
    p.add_argument("--template", default="vote_lookup")
    p.add_argument("--models", default="haiku,sonnet")
    p.add_argument("--surfaces", default="ours,web")
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--repeats", type=int, default=3)
    # --run-id -> write a manifest (lift_analysis reads it); --prereg-sha is the committed
    # pre-registration doc SHA (stamped explicitly, NOT auto-derived from repo HEAD).
    p.add_argument("--run-id", default=None)
    p.add_argument("--prereg-sha", default=None)
    # cells to SKIP, comma-separated "model:surface" (e.g. opus:ours -- goal #2, off the 5 cells)
    p.add_argument("--exclude", default="")
    # resume an interrupted run-id: load its manifest + skip reps already on disk (long runs survive
    # machine sleep / interruption by re-launching with --resume).
    p.add_argument("--resume", action="store_true")
    # dev/holdout split side (Round 2R). Unset -> the template's default ("all" for round-1 lift
    # templates, "dev" for E1); explicit "holdout" is a post-freeze act (leakage-audited).
    p.add_argument("--split", default=None, choices=["all", "dev", "holdout"])
    args = p.parse_args(argv)
    from lab.qualification.admission import AdmissionPurpose
    from lab.qualification.operator import load_operator_context

    admission_controller, admission_decision = load_operator_context(
        expected_purpose=AdmissionPurpose.PAID_EVALUATION
    )
    template_names = [t.strip() for t in args.template.split(",")]
    models = [m.strip() for m in args.models.split(",")]
    surfaces = [s.strip() for s in args.surfaces.split(",")]
    exclude = {x.strip() for x in args.exclude.split(",") if x.strip()}
    if args.run_id:
        run_matrix(
            template_names,
            models,
            surfaces,
            args.n,
            args.seed,
            args.repeats,
            run_id=args.run_id,
            prereg_sha=args.prereg_sha,
            exclude=exclude,
            resume=args.resume,
            split=args.split,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
    else:  # back-compat: no manifest, single or multi template
        for name in template_names:
            run_ablation(
                name,
                models,
                surfaces,
                args.n,
                args.seed,
                args.repeats,
                split=args.split,
                admission_controller=admission_controller,
                admission_decision=admission_decision,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
