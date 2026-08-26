"""FROZEN harness core: DB connection, instance type, gold-validation gate, run loop.

Mirrors autoresearch/prepare.py's discipline: raw psycopg2 against the same Postgres,
one connection per run, gold computed by trusted SQL. The run loop, the gold-validation
gate, and the grading dispatch are the frozen core — not edited to make a task pass.

The connection is opened only for the load phase (precompute + fingerprint + generate);
solvers and graders touch no DB in v1, so it is closed before the solve/grade/write loop.
"""

import dataclasses
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg2

from lab.graders import REFUSAL, grade
from lab.grounding import ground_answer, grounding_eligible, records_from_trajectory
from lab.precompute import precompute
from lab.trace import (
    RunContext,
    build_failure_record,
    build_record,
    content_hash,
    dataset_fingerprint,
    grading_contract_hash,
    write_trace,
)

DEFAULT_DB_URL = "postgresql+asyncpg://legis:legis_dev@localhost:5432/legis"
RUNS_DIR = Path("lab/runs")


def _enforce_run_admission(controller, decision, purpose=None):
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    return enforce_admission(
        controller,
        decision,
        purpose=purpose or AdmissionPurpose.GENERATION,
    )


def get_db_url() -> str:
    """Same DATABASE_URL the app uses, with the asyncpg dialect stripped for psycopg2."""
    return re.sub(r"\+asyncpg", "", os.environ.get("DATABASE_URL", DEFAULT_DB_URL))


def get_connection():
    return psycopg2.connect(get_db_url())


def _load_admitted_coverage_registry(paths, admission_decision):
    from lab.qualification.canonical import sha256_bytes
    from lab.qualification.coverage import (
        CoverageCertificateError,
        CoverageRegistryPaths,
        load_verified_u5_coverage_registry,
        load_verified_u5_successor_coverage_registry,
    )

    if paths is None:
        return None
    if not isinstance(paths, CoverageRegistryPaths):
        raise CoverageCertificateError("coverage registry paths are invalid")
    if paths.authority_commit is not None:
        raise CoverageCertificateError(
            "runtime coverage cannot select historical dependency authority"
        )
    executing_repo = Path(__file__).resolve().parent.parent
    if paths.repo.resolve() != executing_repo:
        raise CoverageCertificateError(
            "coverage registry repo differs from the executing repository"
        )
    root_sha256 = sha256_bytes(paths.root_path.read_bytes())
    admitted = {
        item.sha256
        for item in getattr(getattr(admission_decision, "request", None), "input_artifacts", ())
    }
    if root_sha256 not in admitted:
        raise CoverageCertificateError("U5 root path is not bound by run admission")
    loader = (
        load_verified_u5_successor_coverage_registry
        if paths.authority_kind == "u5_successor"
        else load_verified_u5_coverage_registry
    )
    return loader(
        root_path=paths.root_path,
        bundle_path=paths.bundle_path,
        store_path=paths.store_path,
        repo=executing_repo,
    )


def _resolve_verified_coverage_binding(registry, inst):
    from lab.qualification.coverage import CoverageCertificateError, VerifiedCoverageRegistry

    if not isinstance(registry, VerifiedCoverageRegistry):
        raise CoverageCertificateError("coverage registry is missing or unverified")
    return (
        registry.resolve_instance(
            task_id=inst.template_id,
            prompt=inst.prompt,
            params=inst.params,
        ),
        registry.manifest_sha256,
    )


@dataclass
class Instance:
    instance_id: str  # "{template_id}:{seed}:{key}"
    template_id: str
    tier: str  # cleanliness tier (Family 1 = "C")
    params: dict  # structured params the solver/agent answers over
    prompt: str  # NL question (for the trace / the future live agent)
    gold: Any  # the trusted-SQL gold answer, or REFUSAL
    grader: str  # "exact" | "refusal_correct"
    is_refusal: bool  # True => this is a "not in the data" instance
    refusal_reason: str | None = None  # e.g. "person_not_in_data" (refusal instances only)


class TypedEvaluationIncidentError(RuntimeError):
    """A typed incident row was persisted and execution must stop before another model call."""


def validate_gold(inst: Instance, valid_options: set[str]) -> None:
    """Gold-validation gate: no answerable instance may carry empty/undefined gold,
    and a refusal instance's gold must be exactly REFUSAL (never a numeric/option)."""
    if inst.is_refusal:
        if inst.gold != REFUSAL:
            raise ValueError(
                f"refusal instance {inst.instance_id} has non-refusal gold {inst.gold!r}"
            )
        return
    if inst.gold is None or inst.gold == "" or inst.gold == REFUSAL:
        raise ValueError(
            f"answerable instance {inst.instance_id} has empty/invalid gold {inst.gold!r}"
        )
    if inst.template_id.endswith("vote_lookup") and inst.gold not in valid_options:
        raise ValueError(
            f"{inst.instance_id}: gold {inst.gold!r} not in canonical options {valid_options}"
        )
    # Composite gold gate: a dict gold must be non-empty with every value a non-None int/str
    # (an empty {} would grade as a vacuous pass; a None field would silently mis-grade).
    if inst.grader == "fields":
        if not isinstance(inst.gold, dict) or not inst.gold:
            raise ValueError(f"{inst.instance_id}: 'fields' gold must be a non-empty dict")
        for key, val in inst.gold.items():
            if val is None or isinstance(val, bool) or not isinstance(val, int | str):
                raise ValueError(
                    f"{inst.instance_id}: 'fields' gold[{key!r}]={val!r} must be a non-None int/str"
                )
    # Set gold gate: must be a collection; the EMPTY set is valid (e.g. zero defectors).
    if inst.grader == "set_match" and not isinstance(inst.gold, set | list | tuple):
        raise ValueError(f"{inst.instance_id}: 'set_match' gold must be a set/list/tuple")
    # Scalar-int gold gate (e.g. a defection count; 0 is valid). bool is NOT an int here.
    if inst.grader == "exact_int" and (
        isinstance(inst.gold, bool) or not isinstance(inst.gold, int)
    ):
        raise ValueError(f"{inst.instance_id}: 'exact_int' gold must be an int, got {inst.gold!r}")


def solve_grade_write(
    instances,
    solvers,
    ctx,
    seed: int,
    fh,
    *,
    admission_controller=None,
    admission_decision=None,
    admission_purpose=None,
    coverage_registry_paths=None,
):
    """The frozen per-instance chokepoint: solve -> grade -> write_trace, in this exact order.

    Yields (solver, inst, verdict) so callers accumulate their own view WITHOUT forking the
    grading path: `run()` builds per-solver results; `lab/batch.py` builds corpus stats. Keeping
    this the SINGLE producer of trace records is what the frozen-core discipline protects."""
    admission_decision = _enforce_run_admission(
        admission_controller, admission_decision, admission_purpose
    )
    coverage_registry = _load_admitted_coverage_registry(
        coverage_registry_paths, admission_decision
    )
    from lab.qualification.admission import AdmissionPurpose, enforce_runtime_component_subset
    from lab.qualification.models import ComponentKind

    for solver in solvers:
        for inst in instances:
            admission_decision = _enforce_run_admission(
                admission_controller, admission_decision, admission_purpose
            )
            enforce_runtime_component_subset(
                admission_controller,
                admission_decision,
                purpose=getattr(
                    admission_decision.request,
                    "purpose",
                    admission_purpose or AdmissionPurpose.GENERATION,
                ),
                actual={
                    ComponentKind.TASK: {inst.template_id},
                    ComponentKind.SUBMISSION_SCHEMA: {inst.template_id},
                },
            )
            try:
                answer = solver.solve(inst)
            except Exception as exc:
                from lab.solvers import NO_ANSWER, EvaluatorValidationError

                if not isinstance(exc, EvaluatorValidationError):
                    raise
                extras = dict(getattr(solver, "trace_extras", None) or {})
                from lab.qualification.outcomes import evaluator_failure

                outcome = evaluator_failure(
                    code="submission_mapping_or_validation_error",
                    detail=f"{type(exc).__name__}: {exc}",
                    answer=NO_ANSWER,
                    result_subtype=extras.get("result_subtype"),
                )
                write_trace(
                    build_failure_record(inst, solver, NO_ANSWER, outcome, ctx, seed, extras), fh
                )
                raise TypedEvaluationIncidentError(str(exc)) from exc
            admission_decision = _enforce_run_admission(
                admission_controller, admission_decision, admission_purpose
            )
            # additive agent-telemetry channel; deterministic solvers don't set it (-> None).
            extras = dict(getattr(solver, "trace_extras", None) or {})
            extras["execution_mode"] = admission_decision.request.execution_mode.value
            extras["admission_digest"] = admission_decision.authorization_digest
            # REV 5.3 S3 run-abort invariant: an ACKNOWLEDGED submit must persist as a graded
            # answer. Raises SubmitPersistenceError (apparatus) — deliberately uncaught here:
            # the run stops BEFORE further spend, never a census note after it. (Function-local
            # import: solvers.py imports this module — the harness_frame boundary precedent.)
            if getattr(solver, "trace_extras", None) is not None:
                from lab.solvers import assert_submit_persistence

                try:
                    assert_submit_persistence(
                        extras.get("trajectory"),
                        answer,
                        instance_id=inst.instance_id,
                        grader=inst.grader,
                        template_id=inst.template_id,
                    )
                except Exception as exc:
                    from lab.solvers import EvaluatorValidationError, SubmitPersistenceError

                    if not isinstance(exc, SubmitPersistenceError | EvaluatorValidationError):
                        raise
                    from lab.qualification.outcomes import evaluator_failure

                    outcome = evaluator_failure(
                        code=(
                            "submission_persistence_mismatch"
                            if isinstance(exc, SubmitPersistenceError)
                            else "submission_persistence_replay_error"
                        ),
                        detail=str(exc),
                        answer=answer,
                        result_subtype=extras.get("result_subtype"),
                    )
                    write_trace(
                        build_failure_record(inst, solver, answer, outcome, ctx, seed, extras), fh
                    )
                    raise TypedEvaluationIncidentError(str(exc)) from exc
            from lab.qualification.models import (
                CoverageAssessment,
                CoverageAssessmentStatus,
                CoverageFailureCode,
            )
            from lab.qualification.outcomes import (
                apparatus_failure,
                classify_episode_outcome,
                evaluator_failure,
                tool_failure,
            )

            outcome = classify_episode_outcome(answer=answer, extras=extras)
            coverage = None
            if (
                inst.template_id == "lift.pairwise2_118house"
                and not inst.is_refusal
                and getattr(solver, "kind", None) == "agent"
            ):
                from lab.qualification.coverage import (
                    CoverageCertificateError,
                    assess_pairwise_coverage,
                    coverage_failure_owner,
                )

                try:
                    binding, coverage_manifest_sha256 = _resolve_verified_coverage_binding(
                        coverage_registry, inst
                    )
                    extras["coverage_manifest_sha256"] = coverage_manifest_sha256
                    extras["coverage_candidate_id"] = binding.authority.candidate_id
                    coverage, certified_records = assess_pairwise_coverage(
                        params=inst.params,
                        prompt=inst.prompt,
                        trajectory=extras.get("trajectory"),
                        authority=binding.authority,
                        expectation=binding.expectation,
                    )
                except CoverageCertificateError as exc:
                    coverage = CoverageAssessment(
                        status=CoverageAssessmentStatus.UNAVAILABLE,
                        failure_code=CoverageFailureCode.MISSING_CERTIFICATE,
                        observed_tagged_union_count=0,
                    )
                    certified_records = []
                    outcome = apparatus_failure(
                        code="coverage_certificate_missing",
                        detail=str(exc),
                        answer=answer,
                        result_subtype=extras.get("result_subtype"),
                    )
                except Exception as exc:
                    coverage = CoverageAssessment(
                        status=CoverageAssessmentStatus.EVALUATOR_ERROR,
                        failure_code=CoverageFailureCode.EVALUATOR_ERROR,
                        observed_tagged_union_count=0,
                    )
                    failure = evaluator_failure(
                        code="coverage_evaluator_error",
                        detail=f"{type(exc).__name__}: {exc}",
                        answer=answer,
                        result_subtype=extras.get("result_subtype"),
                    )
                    extras["coverage_assessment"] = coverage
                    write_trace(
                        build_failure_record(inst, solver, answer, failure, ctx, seed, extras), fh
                    )
                    raise TypedEvaluationIncidentError(str(exc)) from exc
                if coverage.status != CoverageAssessmentStatus.COMPLETE:
                    owner = coverage_failure_owner(coverage.failure_code)
                    if owner == "tool":
                        outcome = tool_failure(
                            code="coverage_tool_failure",
                            detail=coverage.failure_code.value,
                            answer=answer,
                            result_subtype=extras.get("result_subtype"),
                        )
                    elif owner == "model":
                        from lab.qualification.outcomes import model_malformation

                        outcome = model_malformation(
                            code="coverage_protocol_failure",
                            detail=coverage.failure_code.value if coverage.failure_code else None,
                            answer=answer,
                            result_subtype=extras.get("result_subtype"),
                        )
                    else:
                        outcome = apparatus_failure(
                            code="coverage_incomplete_or_invalid",
                            detail=coverage.failure_code.value if coverage.failure_code else None,
                            answer=answer,
                            result_subtype=extras.get("result_subtype"),
                        )
            try:
                verdict = grade(inst.grader, inst.gold, answer, is_refusal=inst.is_refusal)
            except Exception as exc:
                failure = evaluator_failure(
                    code="grader_error",
                    detail=f"{type(exc).__name__}: {exc}",
                    answer=answer,
                    result_subtype=extras.get("result_subtype"),
                )
                extras["coverage_assessment"] = coverage
                write_trace(
                    build_failure_record(inst, solver, answer, failure, ctx, seed, extras), fh
                )
                raise TypedEvaluationIncidentError(str(exc)) from exc
            # v2 (REV 4.7): post-verdict grounding — OUTSIDE grade() (graders stay pure and
            # byte-identical). Reconciles the answer against the agent's OWN retrieved records;
            # never gold, no DB. score/passed are NOT recomputed (grounded is diagnostic —
            # _SCORED_SUBSCORES); dataclasses.replace re-runs the Verdict invariants unchanged.
            if (
                not outcome.claim_excluded
                and extras is not None
                and grounding_eligible(
                    solver_kind=getattr(solver, "kind", None),
                    answer_correct=verdict.subscores["answer_correct"],
                    result_subtype=extras.get("result_subtype"),
                )
            ):
                try:
                    g = ground_answer(
                        inst.template_id,
                        inst.params,
                        answer,
                        (
                            certified_records
                            if inst.template_id == "lift.pairwise2_118house"
                            and coverage is not None
                            else records_from_trajectory(extras.get("trajectory"))
                        ),
                        coverage=coverage,
                    )
                except Exception as exc:
                    failure = evaluator_failure(
                        code="grounding_evaluator_error",
                        detail=f"{type(exc).__name__}: {exc}",
                        answer=answer,
                        result_subtype=extras.get("result_subtype"),
                    )
                    extras["coverage_assessment"] = coverage
                    write_trace(
                        build_failure_record(inst, solver, answer, failure, ctx, seed, extras), fh
                    )
                    raise TypedEvaluationIncidentError(str(exc)) from exc
                if g is not None:
                    verdict = dataclasses.replace(
                        verdict, subscores={**verdict.subscores, "grounded": g}
                    )
            extras["outcome"] = outcome
            extras["coverage_assessment"] = coverage
            if isinstance(getattr(solver, "trace_extras", None), dict):
                solver.trace_extras["outcome"] = outcome
                solver.trace_extras["coverage_assessment"] = coverage
            try:
                record = build_record(inst, solver, answer, verdict, ctx, seed, extras=extras)
            except Exception as exc:
                failure = evaluator_failure(
                    code="trace_validation_error",
                    detail=f"{type(exc).__name__}: {exc}",
                    answer=answer,
                    result_subtype=extras.get("result_subtype"),
                )
                write_trace(
                    build_failure_record(inst, solver, answer, failure, ctx, seed, extras), fh
                )
                raise TypedEvaluationIncidentError(str(exc)) from exc
            _enforce_run_admission(admission_controller, admission_decision, admission_purpose)
            write_trace(record, fh)
            yield solver, inst, verdict
            from lab.qualification.outcomes import is_apparatus_outcome

            if is_apparatus_outcome(outcome):
                raise TypedEvaluationIncidentError(
                    f"{inst.instance_id}: typed {outcome.kind.value} ({outcome.code})"
                )


def prepare_run(
    template,
    n: int,
    seed: int,
    valid_options: set[str],
    *,
    admission_controller=None,
    admission_decision=None,
    coverage_registry_paths=None,
    admission_purpose=None,
):
    """The LOAD phase (a zero-behavior split of run()): connect, precompute, build the RunContext
    hashes + dataset fingerprint, generate, and gold-validate. Returns (instances, ctx). Shared by
    run() and the ablation orchestrator so neither duplicates the frozen load glue (validate_gold,
    dataset_fingerprint, the hashes)."""
    admission_decision = _enforce_run_admission(
        admission_controller, admission_decision, admission_purpose
    )
    from lab.qualification.admission import enforce_runtime_component_subset
    from lab.qualification.models import ComponentKind, ExecutionMode

    actual = {ComponentKind.TASK: {template.template_id}}
    if admission_decision.request.execution_mode == ExecutionMode.PRODUCTION:
        actual[ComponentKind.SUBMISSION_SCHEMA] = {template.template_id}
    enforce_runtime_component_subset(
        admission_controller,
        admission_decision,
        purpose=admission_decision.request.purpose,
        actual=actual,
    )
    conn = get_connection()
    try:
        pre = precompute(conn)
        ctx = RunContext(
            grading_contract_hash=grading_contract_hash(),
            content_hash=content_hash(),
            dataset_fingerprint=dataset_fingerprint(conn, pre),
        )
        instances = template.generate(conn, n, seed, pre)
    finally:
        conn.close()  # load-phase only; solvers/graders touch no DB in v1

    if not instances:
        raise RuntimeError(
            f"no instances generated (empty/short DB?); fingerprint={ctx.dataset_fingerprint}"
        )
    for inst in instances:
        validate_gold(inst, valid_options)
    return instances, ctx


def run(
    template,
    solvers,
    n: int,
    seed: int,
    valid_options: set[str],
    *,
    admission_controller=None,
    admission_decision=None,
    coverage_registry_paths=None,
) -> dict:
    """Generate instances for one template, run each solver, grade to a Verdict, and log a
    validated JSONL trace via the single write_trace chokepoint.

    Returns per-solver results: {solver_name: [(instance_id, is_refusal, verdict), ...]}.
    """
    admission_decision = _enforce_run_admission(admission_controller, admission_decision)
    from lab.qualification.admission import (
        AdmissionPurpose,
        admitted_output_dir,
        deterministic_runtime_components,
        enforce_runtime_components,
    )

    if not solvers or any(getattr(solver, "kind", None) != "deterministic" for solver in solvers):
        raise RuntimeError("harness.run supports only explicit deterministic validation solvers")
    admission_decision = enforce_runtime_components(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.GENERATION,
        actual=deterministic_runtime_components(
            {template.template_id}, {solver.name for solver in solvers}
        ),
    )
    instances, ctx = prepare_run(
        template,
        n,
        seed,
        valid_options,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )

    output_dir = admitted_output_dir(
        admission_controller, admission_decision, purpose=AdmissionPurpose.GENERATION
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_path = output_dir / f"{ts}.jsonl"

    results: dict[str, list[tuple[str, bool, Any]]] = {s.name: [] for s in solvers}
    with open(out_path, "a", encoding="utf-8") as fh:
        for solver, inst, verdict in solve_grade_write(
            instances,
            solvers,
            ctx,
            seed,
            fh,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            coverage_registry_paths=coverage_registry_paths,
        ):
            results[solver.name].append((inst.instance_id, inst.is_refusal, verdict))
    return results
