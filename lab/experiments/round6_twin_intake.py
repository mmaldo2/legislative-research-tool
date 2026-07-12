"""Zero-cost Round 6 candidate generation and structural-overlap intake.

This generates no model samples. Run only after the REV 6.1 code/prereg commit:

    python -m lab.experiments.round6_twin_intake
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from lab.ablation import _bind_split, _resolve_template
from lab.experiments.structural_overlap_audit import (
    build_instance_report,
    enforce_instance_overlap_gate,
)
from lab.harness import RUNS_DIR, prepare_run
from lab.qualification.canonical import sha256_digest
from lab.qualification.models import ExecutionMode
from lab.qualification.source_snapshot import (
    CandidateDisposition,
    CandidateLedger,
    FrozenSourceSnapshot,
    Phase1PairwiseSpec,
    regenerate_pairwise2_items,
)
from lab.qualification.store import atomic_write
from src.ingestion.vote_parsers import OPTION_BUCKETS

RUN_ID = "r6intake0"
SEED = 4630
N = 30
TWIN_DESIGN = "r6_ambiguous_v1"
TEMPLATES = ("lift_covoting", "lift_pairwise2", "lift_party_at_vote", "lift_briefing")
SNAPSHOT = RUNS_DIR / "round6_twin_intake_instances.jsonl"
MANIFEST = RUNS_DIR / "round6_twin_intake_manifest.json"


def require_u3_pairwise2_population(
    snapshot: FrozenSourceSnapshot,
    ledger: CandidateLedger,
    spec: Phase1PairwiseSpec,
) -> tuple[str, ...]:
    """Admit only the exact no-top-up U3 population; historical r6intake0 stays diagnostic."""
    if ledger.claim_eligible or ledger.execution_mode != ExecutionMode.QUALIFICATION_ONLY:
        raise RuntimeError("U3 candidate ledger escaped diagnostic qualification isolation")
    if ledger.task_id != spec.task_id or ledger.task_id != snapshot.manifest.task_id:
        raise RuntimeError("U3 task identity mismatch")
    if ledger.spec_sha256 != sha256_digest(spec):
        raise RuntimeError("U3 candidate ledger is stale for the supplied specification")
    if ledger.source_snapshot_sha256 != snapshot.manifest.snapshot.sha256:
        raise RuntimeError("U3 candidate ledger is stale for the supplied source snapshot")
    if ledger.source_manifest_sha256 != sha256_digest(snapshot.manifest):
        raise RuntimeError("U3 source-manifest identity mismatch")
    selected_answerable = [
        item
        for item in ledger.candidates
        if item.construction_class == "answerable_pair" and item.rank < spec.n_answerable
    ]
    selected_twins = [
        item
        for item in ledger.candidates
        if item.construction_class == "ambiguity_twin" and item.rank < spec.n_ambiguity_twins
    ]
    if (
        len(selected_answerable) != spec.n_answerable
        or len(selected_twins) != spec.n_ambiguity_twins
    ):
        raise RuntimeError("U3 candidate ledger has an incomplete selected population")
    rejected = [
        item
        for item in (*selected_answerable, *selected_twins)
        if item.disposition != CandidateDisposition.ACCEPTED
    ]
    if rejected:
        detail = {
            item.candidate_id: item.rejection_reasons
            for item in sorted(rejected, key=lambda entry: entry.candidate_id)
        }
        raise RuntimeError(
            f"U3 selected population contains rejected candidates; no top-up allowed: {detail}"
        )
    return tuple(
        item.candidate_id
        for item in sorted(
            (*selected_answerable, *selected_twins),
            key=lambda entry: (entry.construction_class, entry.rank),
        )
    )


def build_u3_pairwise2_intake(
    snapshot: FrozenSourceSnapshot,
    ledger: CandidateLedger,
    spec: Phase1PairwiseSpec,
) -> tuple[dict, ...]:
    """The only supported post-U3 intake path; exact population, no DB and no top-up."""
    require_u3_pairwise2_population(snapshot, ledger, spec)
    return regenerate_pairwise2_items(snapshot, ledger, spec)


def _qualification_context(controller, decision) -> Path:
    from lab.qualification.admission import AdmissionPurpose, admitted_output_dir

    if (
        not decision.diagnostic_only
        or decision.request.execution_mode != ExecutionMode.QUALIFICATION_ONLY
    ):
        raise RuntimeError("round6 intake requires qualification-only diagnostic authority")
    if decision.request.run_id != RUN_ID:
        raise RuntimeError("round6 intake run_id differs from its admission decision")
    return admitted_output_dir(
        controller,
        decision,
        purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
    )


def _assert_fresh_namespace(output_dir: Path) -> None:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError("qualification-only intake cannot resume a populated namespace")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in sorted(value.items())}
    if isinstance(value, (set, frozenset)):
        return sorted(_jsonable(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _snapshot_row(instance, decision=None) -> dict:
    row = {
        "instance_id": instance.instance_id,
        "template_id": instance.template_id,
        "params": _jsonable(instance.params),
        "prompt": instance.prompt,
        "gold": _jsonable(instance.gold),
        "grader": instance.grader,
        "is_refusal": instance.is_refusal,
        "refusal_reason": instance.refusal_reason,
    }
    if decision is not None:
        from lab.qualification.diagnostic_reporting import labeled

        row.update(
            execution_mode=decision.request.execution_mode.value,
            admission_digest=decision.authorization_digest,
        )
        row = labeled(row)
    return row


def verify_committed_intake(
    *, admission_controller=None, admission_decision=None
) -> dict[str, str]:
    """Immediately verify with the original decision; restart verification needs a new bound run.

    Qualification namespaces are one-shot. A later process must use a distinct qualification
    run_id/output namespace whose input_artifacts bind this manifest and snapshot; it must never
    reauthorize or relabel the populated generation namespace.
    """
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
    )
    output_dir = _qualification_context(admission_controller, admission_decision)
    manifest_path = output_dir / MANIFEST.name
    snapshot_path = output_dir / SNAPSHOT.name
    expected = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        expected.get("execution_mode") != ExecutionMode.QUALIFICATION_ONLY.value
        or expected.get("admission_digest") != admission_decision.authorization_digest
    ):
        raise RuntimeError("committed intake authority differs from its diagnostic decision")
    if (
        expected["seed"] != SEED
        or expected["n"] != N
        or expected["split"] != "dev"
        or expected["train_split"] != "eval"
        or expected["twin_design"] != TWIN_DESIGN
    ):
        raise RuntimeError("committed intake knobs disagree with round6_twin_intake.py")
    rows = []
    contexts = []
    signatures = {}
    for name in TEMPLATES:
        template = _bind_split(_resolve_template(name), "dev", "eval", TWIN_DESIGN)
        instances, ctx = prepare_run(
            template,
            N,
            SEED,
            set(OPTION_BUCKETS),
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            admission_purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
        )
        contexts.append(ctx)
        report = build_instance_report(instances, source=f"verify:{template.template_id}")
        if not report["pass"]:
            raise RuntimeError(f"current {template.template_id} no longer passes overlap")
        actual = report["candidate_signature_sha256"]
        frozen = expected["templates"][template.template_id]["candidate_signature_sha256"]
        if actual != frozen:
            raise RuntimeError(
                f"candidate signature moved for {template.template_id}: {actual} != {frozen}"
            )
        signatures[template.template_id] = actual
        rows.extend(_snapshot_row(instance, admission_decision) for instance in instances)
    rows.sort(key=lambda row: (row["template_id"], row["instance_id"]))
    committed_rows = [
        json.loads(line) for line in snapshot_path.read_text(encoding="utf-8").splitlines()
    ]
    if rows != committed_rows:
        raise RuntimeError("regenerated candidate rows differ from committed snapshot semantics")
    actual_snapshot = _sha256(snapshot_path)
    if actual_snapshot != expected["snapshot_sha256"]:
        raise RuntimeError(
            f"committed snapshot bytes moved: {actual_snapshot} != {expected['snapshot_sha256']}"
        )
    for ctx in contexts:
        if (
            ctx.grading_contract_hash != expected["grading_contract_hash"]
            or ctx.content_hash != expected["content_hash"]
            or ctx.dataset_fingerprint != expected["dataset_fingerprint"]
        ):
            raise RuntimeError("current contract/content/dataset differs from committed intake")
    return signatures


def main(*, admission_controller=None, admission_decision=None) -> int:
    from lab.qualification.admission import AdmissionDeniedError

    raise AdmissionDeniedError(
        "r6intake0 is a preserved retrospective diagnostic and cannot be rerun; "
        "use build_u3_pairwise2_intake with the adopted frozen U3 closure"
    )


def _historical_main(*, admission_controller=None, admission_decision=None) -> int:
    """Preserved implementation for forensic regeneration tests; never an authority path."""
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
    )
    output_dir = _qualification_context(admission_controller, admission_decision)
    output_dir.mkdir(parents=True, exist_ok=True)
    _assert_fresh_namespace(output_dir)
    rows: list[dict] = []
    contexts = []
    templates = {}
    for name in TEMPLATES:
        template = _bind_split(
            _resolve_template(name),
            "dev",
            "eval",
            TWIN_DESIGN,
        )
        instances, ctx = prepare_run(
            template,
            N,
            SEED,
            set(OPTION_BUCKETS),
            admission_controller=admission_controller,
            admission_decision=admission_decision,
            admission_purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
        )
        contexts.append(ctx)
        report_path = output_dir / f"round6_twin_overlap_{template.template_id}.json"
        report = enforce_instance_overlap_gate(
            instances,
            source=f"{RUN_ID}:{template.template_id}",
            report_path=report_path,
            admission_controller=admission_controller,
            admission_decision=admission_decision,
        )
        reasons = Counter(instance.refusal_reason for instance in instances if instance.is_refusal)
        templates[template.template_id] = {
            "instances": len(instances),
            "answerable": sum(not instance.is_refusal for instance in instances),
            "refusals": sum(instance.is_refusal for instance in instances),
            "refusal_reasons": dict(sorted(reasons.items())),
            "candidate_signature_sha256": report["candidate_signature_sha256"],
            "overlap_report": report_path.name,
            "overlap_report_sha256": _sha256(report_path),
        }
        rows.extend(_snapshot_row(instance, admission_decision) for instance in instances)

    signatures = {
        (
            ctx.grading_contract_hash,
            ctx.content_hash,
            json.dumps(ctx.dataset_fingerprint, sort_keys=True),
        )
        for ctx in contexts
    }
    if len(signatures) != 1:
        raise RuntimeError(f"candidate contexts moved across templates: {signatures}")

    rows.sort(key=lambda row: (row["template_id"], row["instance_id"]))
    snapshot_path = output_dir / SNAPSHOT.name
    snapshot_payload = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows).encode()
    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
    )
    atomic_write(
        snapshot_path,
        snapshot_payload,
    )
    ctx = contexts[0]
    modules = [
        Path("lab/experiments/lift_instances.py"),
        Path("lab/experiments/structural_overlap_audit.py"),
        Path("lab/experiments/round6_twin_intake.py"),
        Path("lab/ablation.py"),
    ]
    manifest = {
        "schema_version": "round6-twin-intake/v1",
        "protocol": "REV 6.1 zero-cost fresh-twin intake",
        "run_id": RUN_ID,
        "seed": SEED,
        "n": N,
        "split": "dev",
        "train_split": "eval",
        "twin_design": TWIN_DESIGN,
        "no_model_sampling": True,
        "execution_mode": admission_decision.request.execution_mode.value,
        "admission_digest": admission_decision.authorization_digest,
        "grading_contract_hash": ctx.grading_contract_hash,
        "content_hash": ctx.content_hash,
        "dataset_fingerprint": ctx.dataset_fingerprint,
        "templates": templates,
        "snapshot": snapshot_path.name,
        "snapshot_sha256": _sha256(snapshot_path),
        "module_sha256": {path.as_posix(): _sha256(path) for path in modules},
    }
    from lab.qualification.diagnostic_reporting import labeled

    manifest = labeled(manifest)
    manifest_payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE,
    )
    atomic_write(
        output_dir / MANIFEST.name,
        manifest_payload,
    )
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    from lab.qualification.admission import AdmissionPurpose
    from lab.qualification.operator import load_operator_context

    _controller, _decision = load_operator_context(
        expected_purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    raise SystemExit(main(admission_controller=_controller, admission_decision=_decision))
