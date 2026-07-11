"""Shared fail-closed writer for permanently non-claimable diagnostic artifacts."""

from __future__ import annotations

import json
from pathlib import Path

from .admission import (
    AdmissionDeniedError,
    AdmissionPurpose,
    admitted_output_dir,
    enforce_admission,
)
from .models import ExecutionMode
from .store import atomic_write

DIAGNOSTIC_LABELS = {
    "execution_mode": ExecutionMode.QUALIFICATION_ONLY.value,
    "analysis_only": True,
    "claim_eligible": False,
}


def require_diagnostic_publication(controller, decision, *, run_id: str):
    decision = enforce_admission(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    if not hasattr(decision, "request"):
        raise AdmissionDeniedError("diagnostic publication lacks an admission decision")
    request = decision.request
    if (
        not decision.diagnostic_only
        or request.execution_mode != ExecutionMode.QUALIFICATION_ONLY
        or request.run_id != run_id
    ):
        raise AdmissionDeniedError(
            "diagnostic publication requires exact qualification-only authority"
        )
    output_dir = admitted_output_dir(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    if output_dir.name != run_id:
        raise AdmissionDeniedError("diagnostic output namespace must end in its run_id")
    return decision, output_dir


def labeled(payload: dict) -> dict:
    return {**payload, **DIAGNOSTIC_LABELS}


def publish_json(path: Path, payload: dict, *, controller, decision) -> None:
    decision = enforce_admission(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    output_dir = admitted_output_dir(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    if path.parent.resolve() != output_dir.resolve():
        raise AdmissionDeniedError("diagnostic write escaped its admitted namespace")
    rendered = (json.dumps(labeled(payload), indent=2, sort_keys=True) + "\n").encode()
    enforce_admission(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    atomic_write(path, rendered)


def publish_jsonl(path: Path, rows: list[dict], *, controller, decision) -> None:
    decision = enforce_admission(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    output_dir = admitted_output_dir(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    if path.parent.resolve() != output_dir.resolve():
        raise AdmissionDeniedError("diagnostic write escaped its admitted namespace")
    payload = "".join(json.dumps(labeled(row), sort_keys=True) + "\n" for row in rows)
    enforce_admission(
        controller, decision, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE
    )
    atomic_write(path, payload.encode("utf-8"))
