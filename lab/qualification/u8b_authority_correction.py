"""Append-only U8B authority correction for feasible Tinker-native lineage evidence.

This module is deliberately provider-free.  It freezes the corrected future evidence
semantics while preserving every historical U8/U8B authority byte-for-byte.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .external_lineage_availability import validate_repository_relative_path
from .models import AuthorityModel
from .store import atomic_write

AUTHORITY_COMMIT_SHA = "213a272385b4225b1042e9a1c0976d65a040d356"
AUTHORITY_RECORD_BYTES_SHA256 = (
    "9db37fee5763647cc3572d1e63e1568e16b279835189c9824f0b744ad97a1990"
)
AUTHORITY_RECORD_SHA256 = "8f476ae96a5d743d98d3e3bcb81348beba2fedd0eb57931ad5a1f6c632e22014"
AUTHORITY_RECORD_PATH = "lab/qualification/specs/u8b_tinker_native_authority_correction.json"

HISTORICAL_AUTHORITY_SHA256S = {
    "docs/plans/2026-07-15-rev6.9-u8-canary-challenge-prereg.md": (
        "655a942b9888c6f673bd6144751c05ababc3ae7e43beec03faaea6621d0cfe4f"
    ),
    "docs/plans/2026-07-15-u8-qualification-status.md": (
        "f078cf8aefdfb2aac45b46cbc9e7a87fdbc79aaf05bf807634b866f2ffe5da86"
    ),
    "docs/plans/2026-07-15-u8-corrective-addendum.md": (
        "181d24c507b91224f0792688fc7c0fbf73f0fb67b65f7c36bc353e74db2ced8c"
    ),
    "docs/plans/2026-07-16-u8b-external-lineage-blocked.md": (
        "b0ea3f11a27cb7e16bc80300768010aa09ccb58370e9bd958aeae3375f76796e"
    ),
    "lab/qualification/specs/u8_blocked_status.json": (
        "524fe312f01cc0e060de5b9608e598ef76fb4130c9cdd9e52fedc2c5099cbe95"
    ),
    "lab/qualification/specs/u8b_predecessor_blocker.json": (
        "b91841b579c1ec5bf07dea108bd9e4b80149539b6fadbbf635ab1e66e3ee7a10"
    ),
}

RETIRED_INFEASIBLE_PREDICATES = (
    "provider_authenticated_immutable_weight_digest",
    "provider_signed_lineage_and_service_package",
    "explicit_provider_no_fallback_attestation",
)

REQUIRED_TINKER_NATIVE_PREDICATES = (
    "exact_authenticated_tinker_training_run_identity",
    "exact_base_model_identity",
    "immutable_training_configuration_identity",
    "immutable_runtime_and_package_identity",
    "exact_checkpoint_path",
    "exact_sampler_or_model_path",
    "authenticated_checkpoint_acquisition_via_tinker_api",
    "locally_computed_archive_sha256",
    "locally_computed_archive_size_bytes",
    "retained_exact_archive_outside_git",
    "committed_content_addressed_archive_manifest",
    "authenticated_endpoint_introspection_base_model_binding",
    "authenticated_endpoint_introspection_exact_model_path_binding",
    "invalid_or_nonexistent_path_fails_loudly",
    "candidate_specific_behavioral_identity_canaries",
    "canaries_distinguish_candidate_from_base_and_substituted_checkpoints",
    "canonical_acquisition_journal_timestamp",
    "canonical_acquisition_journal_sdk_and_api_version",
    "canonical_acquisition_journal_request_class",
    "canonical_acquisition_journal_response_hashes",
    "canonical_acquisition_journal_endpoint_identity",
    "canonical_acquisition_journal_call_count_and_cost",
    "u9_independent_replayability",
)

DETECTION_TARGETS = (
    "accidental_candidate_substitution",
    "accidental_checkpoint_substitution",
    "stale_paths",
    "configuration_mistakes",
    "silent_fallback_behavior",
    "replay",
    "local_evidence_tampering",
)

_SECRET_MATERIAL = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer|secret|password|token)\s*[:=]\s*[^\s,}\]]+"
)


class HistoricalAuthorityFile(AuthorityModel):
    schema_version: Literal["u8b-historical-authority-file/v1"] = (
        "u8b-historical-authority-file/v1"
    )
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        return validate_repository_relative_path(value, "historical authority path")

    @model_validator(mode="after")
    def _frozen_identity(self) -> HistoricalAuthorityFile:
        if HISTORICAL_AUTHORITY_SHA256S.get(self.path) != self.sha256:
            raise ValueError("historical authority identity differs from frozen bytes")
        return self


class CorrectedThreatModel(AuthorityModel):
    schema_version: Literal["u8b-corrected-threat-model/v2"] = (
        "u8b-corrected-threat-model/v2"
    )
    provider_assumption: Literal["honest_but_fallible"] = "honest_but_fallible"
    detects: tuple[str, ...] = DETECTION_TARGETS
    malicious_provider_protected: Literal[False] = False
    compromised_local_environment_protected: Literal[False] = False
    stronger_model_requires: Literal[
        "provider_cooperation_or_trusted_execution_infrastructure"
    ] = "provider_cooperation_or_trusted_execution_infrastructure"
    stronger_model_in_scope: Literal[False] = False

    @model_validator(mode="after")
    def _exact_targets(self) -> CorrectedThreatModel:
        if self.detects != DETECTION_TARGETS:
            raise ValueError("corrected threat-model detection targets differ")
        return self


class U8BAuthorityCorrection(AuthorityModel):
    schema_version: Literal["u8b-authority-correction/v2"] = "u8b-authority-correction/v2"
    phase: Literal["U8B-phase-1-authority-correction"] = "U8B-phase-1-authority-correction"
    effective_for_future_evidence_only: Literal[True] = True
    correction_is_append_only: Literal[True] = True
    historical_v1_meaning_unchanged: Literal[True] = True
    historical_authority: tuple[HistoricalAuthorityFile, ...]
    threat_model: CorrectedThreatModel = CorrectedThreatModel()
    retired_infeasible_predicates: tuple[str, ...] = RETIRED_INFEASIBLE_PREDICATES
    required_future_evidence: tuple[str, ...] = REQUIRED_TINKER_NATIVE_PREDICATES
    local_archive_hash_is_provider_signed: Literal[False] = False
    authenticated_api_capture_is_provider_signed: Literal[False] = False
    u9_approval_required_for_u8b: Literal[False] = False
    u9_role: Literal["later_independent_reconstruction_and_review"] = (
        "later_independent_reconstruction_and_review"
    )
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal[0.0] = 0.0
    u8b_complete: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    u9_started: Literal[False] = False
    status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact_correction(self) -> U8BAuthorityCorrection:
        expected_history = tuple(HISTORICAL_AUTHORITY_SHA256S.items())
        observed_history = tuple((item.path, item.sha256) for item in self.historical_authority)
        if observed_history != expected_history:
            raise ValueError("historical authority inventory differs")
        if self.retired_infeasible_predicates != RETIRED_INFEASIBLE_PREDICATES:
            raise ValueError("retired infeasible predicates differ")
        if self.required_future_evidence != REQUIRED_TINKER_NATIVE_PREDICATES:
            raise ValueError("required Tinker-native evidence predicates differ")
        payload = self.model_dump(mode="json", exclude={"record_sha256"})
        serialized = json.dumps(payload, sort_keys=True)
        if _SECRET_MATERIAL.search(serialized):
            raise ValueError("authority correction must not contain secret material")
        if self.record_sha256 != sha256_digest(payload):
            raise ValueError("authority correction digest differs")
        return self

    @classmethod
    def from_canonical_bytes(cls, payload: bytes) -> U8BAuthorityCorrection:
        model = validate_canonical_bytes(payload, cls)
        if not isinstance(model, cls):
            raise TypeError("canonical validator returned an unexpected model type")
        return model


def build_u8b_authority_correction(repo: Path) -> U8BAuthorityCorrection:
    historical = []
    for relative_path, expected_sha256 in HISTORICAL_AUTHORITY_SHA256S.items():
        path = repo / relative_path
        if not path.is_file():
            raise ValueError(f"historical authority is missing: {relative_path}")
        observed_sha256 = sha256_bytes(path.read_bytes())
        if observed_sha256 != expected_sha256:
            raise ValueError(f"historical authority bytes changed: {relative_path}")
        historical.append(HistoricalAuthorityFile(path=relative_path, sha256=observed_sha256))
    draft = U8BAuthorityCorrection.model_construct(
        historical_authority=tuple(historical), record_sha256="0" * 64
    )
    values = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BAuthorityCorrection(**values, record_sha256=sha256_digest(values))


def assert_authority_precedes(
    repo: Path, authority_commit_sha: str, governed_commit_sha: str
) -> None:
    """Require the authority commit to be a strict ancestor of a governed artifact commit."""
    if authority_commit_sha == governed_commit_sha:
        raise ValueError("authority correction must strictly predate every governed artifact")
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", authority_commit_sha, governed_commit_sha],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ValueError("authority correction must strictly predate every governed artifact")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    record = build_u8b_authority_correction(args.repo.resolve())
    payload = canonical_json_bytes(record)
    if args.output is None:
        print(payload.decode("utf-8"))
    else:
        atomic_write(args.output, payload)
        print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "AUTHORITY_COMMIT_SHA",
    "AUTHORITY_RECORD_BYTES_SHA256",
    "AUTHORITY_RECORD_PATH",
    "AUTHORITY_RECORD_SHA256",
    "HISTORICAL_AUTHORITY_SHA256S",
    "REQUIRED_TINKER_NATIVE_PREDICATES",
    "U8BAuthorityCorrection",
    "assert_authority_precedes",
    "build_u8b_authority_correction",
]
