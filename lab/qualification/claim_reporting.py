"""Fail-closed publication boundary for licensed claims derived from analysis artifacts."""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

from .admission import (
    AdmissionDeniedError,
    AdmissionPurpose,
    admitted_output_dir,
    enforce_admission,
    snapshot_input_artifacts,
)
from .canonical import sha256_digest
from .models import ExecutionMode
from .store import atomic_write


def publish_claim(
    analysis_path: Path,
    *,
    claim_license: dict,
    admission_controller=None,
    admission_decision=None,
) -> dict:
    """Publish only the exact claim licensed by an admitted production analysis artifact."""
    decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.CLAIM_GENERATION,
    )
    request = decision.request
    if decision.diagnostic_only or request.execution_mode != ExecutionMode.PRODUCTION:
        raise AdmissionDeniedError("claim generation requires production authority")
    analysis_path = Path(analysis_path)
    if not analysis_path.is_absolute():
        analysis_path = admission_controller.workspace_root.joinpath(
            *PurePosixPath(analysis_path.as_posix()).parts
        )
    payloads = snapshot_input_artifacts(admission_controller, decision, [analysis_path])
    try:
        analysis = json.loads(payloads[analysis_path.resolve()])
    except (OSError, ValueError) as exc:
        raise AdmissionDeniedError("claim input is not a readable JSON analysis artifact") from exc
    if (
        analysis.get("analysis_only") is not True
        or analysis.get("claim_eligible") is not False
        or analysis.get("execution_mode") != ExecutionMode.PRODUCTION.value
        or not analysis.get("analysis_admission_digest")
    ):
        raise AdmissionDeniedError("claim input lacks production analysis provenance")
    if analysis.get("run_id") != request.run_id:
        raise AdmissionDeniedError("claim and analysis run identities disagree")
    if analysis.get("experiment_spec_hash") != request.experiment_spec_hash:
        raise AdmissionDeniedError("claim and analysis experiment specs disagree")
    if analysis.get("claim_license") != claim_license:
        raise AdmissionDeniedError("requested claim is absent from the analysis claim license")
    required_license = {"claim_id", "text", "inference_population"}
    if not isinstance(claim_license, dict) or not required_license.issubset(claim_license):
        raise AdmissionDeniedError("claim license is incomplete")

    output_dir = admitted_output_dir(
        admission_controller, decision, purpose=AdmissionPurpose.CLAIM_GENERATION
    )
    output_path = output_dir / f"claim_{request.run_id}.json"
    report = {
        "schema_version": "licensed-claim/v1",
        "run_id": request.run_id,
        "experiment_spec_hash": request.experiment_spec_hash,
        "execution_mode": ExecutionMode.PRODUCTION.value,
        "claim_license": claim_license,
        "source_analysis_sha256": request.input_artifacts[0].sha256,
        "claim_admission_digest": decision.authorization_digest,
    }
    report["claim_payload_sha256"] = sha256_digest(report)
    output_payload = (json.dumps(report, indent=2) + "\n").encode("utf-8")
    decision = enforce_admission(
        admission_controller,
        decision,
        purpose=AdmissionPurpose.CLAIM_GENERATION,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    enforce_admission(
        admission_controller,
        decision,
        purpose=AdmissionPurpose.CLAIM_GENERATION,
    )
    atomic_write(output_path, output_payload)
    return report
