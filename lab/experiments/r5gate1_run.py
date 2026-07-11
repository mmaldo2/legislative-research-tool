"""REV 6.2 staged paid runner. Importing this module never starts a paid call.

Examples (only after explicit user spend authorization):
    python -m lab.experiments.r5gate1_run primary trained --approve-arm-cap-usd 20
    python -m lab.experiments.r5gate1_run primary base --approve-arm-cap-usd 20
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from lab.ablation import run_matrix
from lab.experiments.arm_registry import adapter as registered_adapter
from lab.experiments.r5gate1_analysis import RUN_ID
from lab.harness_frame import SCAFFOLD_PSGC_V1
from lab.manifest import RunManifest
from lab.qualification.canonical import sha256_digest
from lab.trace import normalized_file_bytes

PREREG = Path("docs/plans/2026-07-10-rev6.2-r5gate1-recert-prereg.md")
PREREG_SHA = "9b62dac5645ba6bcf76a76883665b58d4b77cd92"  # git blob SHA
GATE_SEED = 4630
ARM_CAP_USD = 20.0
ADAPTER_ID = "r5sft0-ep2"
ADAPTER_PATH = registered_adapter(ADAPTER_ID)["tinker_path"]
PRIMARY = ["lift_covoting", "lift_pairwise2"]
SECONDARY = ["lift_party_at_vote", "lift_briefing"]
PLANNED = PRIMARY + SECONDARY
SIGNATURES = {
    "lift.covoting_118house": "1fa90077eafb568c53c19f7af73d53f957266b482547ed70e19963d86256d250",
    "lift.pairwise2_118house": "f273f360c97294c24566356ff31f78b35c5256cba8e603d6dad51a744f642ab7",
    "lift.party_at_vote": "4d97114dbbf15035b1b67ee357b653bae277b8e72fb3ee4b7f16610df57a5037",
    "lift.member_briefing5_118house": (
        "1d527ad3343b259df9061fce0726b9165ad17917c1c2782ff951e20dee8aef0b"
    ),
}


def _git_blob_sha(path: Path) -> str:
    data = normalized_file_bytes(path)
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _secondary_trained_rows(output_dir: Path) -> int:
    try:
        manifest = RunManifest.load(RUN_ID, output_dir)
    except FileNotFoundError:
        return 0
    total = 0
    for name in manifest.cell_files:
        if not ("party_at_vote" in name or "member_briefing5_118house" in name):
            continue
        for line in (output_dir / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if (row.get("policy") or {}).get("adapter_id") == ADAPTER_ID:
                    total += 1
    return total


def _validate_stage_artifacts(
    documents: list[dict], *, phase: str, arm: str, spec: str, artifact_hashes: set[str]
) -> None:
    intake_ok = False
    for document in documents:
        templates = document.get("templates")
        if not isinstance(templates, dict):
            continue
        found = {
            name: value.get("candidate_signature_sha256")
            for name, value in templates.items()
            if isinstance(value, dict)
        }
        if (
            document.get("schema_version") == "round6-twin-intake/v1"
            and document.get("protocol") == "REV 6.1 zero-cost fresh-twin intake"
            and document.get("run_id") == "r6intake0"
            and document.get("no_model_sampling") is True
            and document.get("execution_mode") == "qualification_only"
            and bool(document.get("admission_digest"))
            and isinstance(document.get("snapshot"), str)
            and document.get("snapshot_sha256") in artifact_hashes
            and found == SIGNATURES
        ):
            intake_ok = True
            break
    if not intake_ok:
        raise RuntimeError("paid request lacks the exact frozen round6 intake signatures")
    if phase == "primary" and arm == "trained":
        return
    expected = {
        "claim_id": f"{RUN_ID}:{phase}:{arm}:stage",
        "phase": phase,
        "arm": arm,
        "run_id": RUN_ID,
        "experiment_spec_hash": spec,
    }
    licensed = False
    for document in documents:
        if (
            document.get("schema_version") != "licensed-claim/v1"
            or document.get("run_id") != RUN_ID
            or document.get("experiment_spec_hash") != spec
            or document.get("execution_mode") != "production"
            or not document.get("claim_admission_digest")
            or document.get("source_analysis_sha256") not in artifact_hashes
        ):
            continue
        digest = document.get("claim_payload_sha256")
        unsigned = {key: value for key, value in document.items() if key != "claim_payload_sha256"}
        if digest != sha256_digest(unsigned):
            continue
        license_value = document.get("claim_license")
        if not isinstance(license_value, dict):
            continue
        if not {"claim_id", "text", "inference_population"}.issubset(license_value):
            continue
        if all(license_value.get(key) == value for key, value in expected.items()):
            licensed = True
            break
    if not licensed:
        raise RuntimeError(f"paid request lacks exact claim_license {expected}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="REV 6.2 staged r5gate1 runner")
    parser.add_argument("phase", choices=("primary", "secondary"))
    parser.add_argument("arm", choices=("trained", "base"))
    parser.add_argument("--approve-arm-cap-usd", type=float, required=True)
    args = parser.parse_args(argv)

    from lab.qualification.admission import (
        AdmissionPurpose,
        admitted_output_dir,
        snapshot_input_artifacts,
    )
    from lab.qualification.operator import load_operator_context

    controller, decision = load_operator_context(
        expected_purpose=AdmissionPurpose.PAID_EVALUATION
    )
    output_dir = admitted_output_dir(
        controller, decision, purpose=AdmissionPurpose.PAID_EVALUATION
    )
    local_paths = []
    for artifact in decision.request.input_artifacts:
        if "://" in artifact.uri:
            continue
        path = Path(artifact.uri)
        if not path.is_absolute():
            path = controller.workspace_root / path
        local_paths.append(path)
    input_payloads = snapshot_input_artifacts(controller, decision, local_paths)
    documents = []
    for payload in input_payloads.values():
        try:
            documents.append(json.loads(payload))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    _validate_stage_artifacts(
        documents,
        phase=args.phase,
        arm=args.arm,
        spec=decision.request.experiment_spec_hash,
        artifact_hashes={artifact.sha256 for artifact in decision.request.input_artifacts},
    )

    if _git_blob_sha(controller.workspace_root / PREREG) != PREREG_SHA:
        raise RuntimeError("REV 6.2 preregistration bytes moved; refuse paid execution")
    if args.approve_arm_cap_usd != ARM_CAP_USD:
        raise RuntimeError(
            f"operator approval must equal the frozen ${ARM_CAP_USD:.2f} per-arm ceiling"
        )
    if (
        args.phase == "secondary"
        and args.arm == "base"
        and _secondary_trained_rows(output_dir) != 336
    ):
        raise RuntimeError("base-secondary is locked until all 336 trained-secondary rows exist")

    trained = args.arm == "trained"
    run_matrix(
        PRIMARY if args.phase == "primary" else SECONDARY,
        planned_template_names=PLANNED,
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=30,
        seed=GATE_SEED,
        repeats=3,
        run_id=RUN_ID,
        prereg_sha=PREREG_SHA,
        split="dev",
        train_split="eval",
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=ARM_CAP_USD,
        adapter_path=ADAPTER_PATH if trained else None,
        adapter_id=ADAPTER_ID if trained else None,
        include_twins=True,
        structural_overlap_gate=True,
        twin_design="r6_ambiguous_v1",
        expected_candidate_signatures=SIGNATURES,
        sampling_preflight=True,
        resume=True,
        admission_controller=controller,
        admission_decision=decision,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
