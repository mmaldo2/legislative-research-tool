"""Single operator-owned bridge from signed authority to executable launchers."""

from __future__ import annotations

from .admission import (
    AdmissionController,
    AdmissionDeniedError,
    AdmissionPurpose,
    AdmissionRequest,
)
from .canonical import validate_canonical_bytes
from .production_authority import DEFAULT_AUTHORITY_DIR

DEFAULT_REQUEST_PATH = DEFAULT_AUTHORITY_DIR / "admission-request-v1.json"


def load_operator_context(
    *, expected_purpose: AdmissionPurpose
) -> tuple[AdmissionController, object]:
    """Load the one external request beside the authority bundle; callers cannot choose a path."""
    try:
        payload = DEFAULT_REQUEST_PATH.read_bytes()
        request = validate_canonical_bytes(payload, AdmissionRequest)
    except (OSError, ValueError, TypeError) as exc:
        raise AdmissionDeniedError("operator admission request is absent or malformed") from exc
    if request.purpose != expected_purpose:
        raise AdmissionDeniedError(
            f"operator admission purpose mismatch: {request.purpose.value} != "
            f"{expected_purpose.value}"
        )
    controller = AdmissionController.from_signed_authority()
    return controller, controller.authorize(request)
