"""Public claim publication remains unavailable until genuine U9 authority exists."""

from __future__ import annotations

from pathlib import Path

from .admission import AdmissionDeniedError


def publish_claim(
    analysis_path: Path,
    *,
    claim_license: dict,
    admission_controller=None,
    admission_decision=None,
    analysis_admission_controller=None,
    analysis_admission_decision=None,
) -> dict:
    """Fail before reads or writes; U7 cannot mint or verify public claim authority."""

    del (
        analysis_path,
        claim_license,
        admission_controller,
        admission_decision,
        analysis_admission_controller,
        analysis_admission_decision,
    )
    raise AdmissionDeniedError(
        "public claim publishing requires externally authenticated U9 claim-release authority"
    )
