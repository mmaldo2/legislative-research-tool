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
from src.ingestion.vote_parsers import OPTION_BUCKETS

RUN_ID = "r6intake0"
SEED = 4630
N = 30
TWIN_DESIGN = "r6_ambiguous_v1"
TEMPLATES = ("lift_covoting", "lift_pairwise2", "lift_party_at_vote", "lift_briefing")
SNAPSHOT = RUNS_DIR / "round6_twin_intake_instances.jsonl"
MANIFEST = RUNS_DIR / "round6_twin_intake_manifest.json"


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


def _snapshot_row(instance) -> dict:
    return {
        "instance_id": instance.instance_id,
        "template_id": instance.template_id,
        "params": _jsonable(instance.params),
        "prompt": instance.prompt,
        "gold": _jsonable(instance.gold),
        "grader": instance.grader,
        "is_refusal": instance.is_refusal,
        "refusal_reason": instance.refusal_reason,
    }


def verify_committed_intake() -> dict[str, str]:
    """Regenerate and compare every candidate byte-signature without writing any artifact."""
    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))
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
        instances, ctx = prepare_run(template, N, SEED, set(OPTION_BUCKETS))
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
        rows.extend(_snapshot_row(instance) for instance in instances)
    rows.sort(key=lambda row: (row["template_id"], row["instance_id"]))
    committed_rows = [
        json.loads(line) for line in SNAPSHOT.read_text(encoding="utf-8").splitlines()
    ]
    if rows != committed_rows:
        raise RuntimeError("regenerated candidate rows differ from committed snapshot semantics")
    actual_snapshot = _sha256(SNAPSHOT)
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


def main() -> int:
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
        instances, ctx = prepare_run(template, N, SEED, set(OPTION_BUCKETS))
        contexts.append(ctx)
        report_path = RUNS_DIR / f"round6_twin_overlap_{template.template_id}.json"
        report = enforce_instance_overlap_gate(
            instances,
            source=f"{RUN_ID}:{template.template_id}",
            report_path=report_path,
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
        rows.extend(_snapshot_row(instance) for instance in instances)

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
    SNAPSHOT.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )
    ctx = contexts[0]
    modules = [
        Path("lab/experiments/lift_instances.py"),
        Path("lab/experiments/structural_overlap_audit.py"),
        Path("lab/experiments/round6_twin_intake.py"),
        Path("lab/ablation.py"),
    ]
    manifest = {
        "protocol": "REV 6.1 zero-cost fresh-twin intake",
        "run_id": RUN_ID,
        "seed": SEED,
        "n": N,
        "split": "dev",
        "train_split": "eval",
        "twin_design": TWIN_DESIGN,
        "no_model_sampling": True,
        "grading_contract_hash": ctx.grading_contract_hash,
        "content_hash": ctx.content_hash,
        "dataset_fingerprint": ctx.dataset_fingerprint,
        "templates": templates,
        "snapshot": SNAPSHOT.name,
        "snapshot_sha256": _sha256(SNAPSHOT),
        "module_sha256": {path.as_posix(): _sha256(path) for path in modules},
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
