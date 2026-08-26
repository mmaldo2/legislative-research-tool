"""Single operator-owned bridge from signed authority to executable launchers."""

from __future__ import annotations

import os

from .admission import (
    AdmissionController,
    AdmissionDeniedError,
    AdmissionPurpose,
    AdmissionRequest,
)
from .canonical import validate_canonical_bytes
from .production_authority import (
    DEFAULT_AUTHORITY_DIR,
    validate_expected_root_public_key_sha256,
)

DEFAULT_REQUEST_PATH = DEFAULT_AUTHORITY_DIR / "admission-request-v1.json"
PRODUCTION_ROOT_SHA256_ENV = "LEGISLATIVE_RESEARCH_TOOL_PRODUCTION_ROOT_SHA256"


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
    try:
        expected_root_public_key_sha256 = validate_expected_root_public_key_sha256(
            os.environ[PRODUCTION_ROOT_SHA256_ENV]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise AdmissionDeniedError(
            "operator production root SHA-256 is absent or malformed"
        ) from exc
    controller = AdmissionController.from_signed_authority(
        expected_root_public_key_sha256=expected_root_public_key_sha256
    )
    return controller, controller.authorize(request)
