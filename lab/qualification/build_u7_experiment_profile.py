"""Build the immutable U7r2 profile after the spec/preregistration commit boundary."""

from __future__ import annotations

import argparse
import re
from pathlib import Path, PurePosixPath

from .build_round6_u7r2_spec import (
    PROFILE_INPUTS_PATH,
    Round6U7r2ProfileInputs,
)
from .canonical import sha256_bytes
from .u7_experiment_contract import (
    U6_BUNDLE_SHA256,
    U6_EVIDENCE_COMMIT_SHA,
    U6_MANIFEST_SHA256,
    U6_ROOT_SHA256,
    U7ContractError,
    U7ExperimentProfile,
    canonical_document_bytes,
    git_show,
    verify_ancestor,
)
from .verify_u7_experiment_contract import _publish_immutable_bytes

PROFILE_PATH = "lab/qualification/specs/phase1_pairwise2_u7r2_profile.json"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


def _normalized_repo_path(value: str, label: str) -> str:
    path = PurePosixPath(value)
    if value != path.as_posix() or path.is_absolute() or ".." in path.parts:
        raise U7ContractError(f"{label} must be normalized and repository-relative")
    return value


def assemble_u7_experiment_profile(
    profile_inputs: Round6U7r2ProfileInputs,
    *,
    spec_commit_sha: str,
    prereg_path: str,
    prereg_commit_sha: str,
    prereg_payload: bytes,
) -> U7ExperimentProfile:
    """Project authenticated freeze inputs into the small governing U7 profile."""

    for label, value in (
        ("spec commit", spec_commit_sha),
        ("preregistration commit", prereg_commit_sha),
    ):
        if not _COMMIT.fullmatch(value):
            raise U7ContractError(f"{label} must be an exact lowercase Git commit")
    _normalized_repo_path(prereg_path, "preregistration path")

    return U7ExperimentProfile(
        schema_version="phase1-pairwise2-u7-experiment-profile/v2",
        implementation_commit_sha=profile_inputs.implementation_commit_sha,
        spec_commit_sha=spec_commit_sha,
        spec_path=profile_inputs.experiment_spec.path,
        spec_file_sha256=profile_inputs.experiment_spec.sha256,
        spec_semantic_sha256=profile_inputs.experiment_spec_semantic_sha256,
        prereg_path=prereg_path,
        prereg_commit_sha=prereg_commit_sha,
        prereg_file_sha256=sha256_bytes(prereg_payload),
        schedule_path=profile_inputs.schedule.path,
        schedule_file_sha256=profile_inputs.schedule.sha256,
        apparatus_smoke_prompt_path=profile_inputs.apparatus_smoke_prompt.path,
        apparatus_smoke_prompt_file_sha256=profile_inputs.apparatus_smoke_prompt.sha256,
        apparatus_smoke_gold_path=profile_inputs.apparatus_smoke_gold.path,
        apparatus_smoke_gold_file_sha256=profile_inputs.apparatus_smoke_gold.sha256,
        predecessor_evidence_commit_sha=U6_EVIDENCE_COMMIT_SHA,
        predecessor_root_sha256=U6_ROOT_SHA256,
        predecessor_manifest_sha256=U6_MANIFEST_SHA256,
        predecessor_bundle_sha256=U6_BUNDLE_SHA256,
        base_model_id="Qwen/Qwen3.5-4B",
        blockers=profile_inputs.blockers,
        successor_sequence=profile_inputs.successor_sequence,
    )


def _require_git_pin(repo: Path, commit: str, path: str, sha256: str, size_bytes: int) -> bytes:
    payload = git_show(repo, commit, path)
    if sha256_bytes(payload) != sha256 or len(payload) != size_bytes:
        raise U7ContractError(f"committed profile input {path} differs from its freeze pin")
    if (repo / path).read_bytes() != payload:
        raise U7ContractError(f"runtime profile input {path} differs from its governing commit")
    return payload


def build_u7_experiment_profile(
    *,
    repo: Path,
    profile_inputs_path: str,
    spec_commit_sha: str,
    prereg_path: str,
    prereg_commit_sha: str,
) -> U7ExperimentProfile:
    """Authenticate committed inputs and build a deterministic, still-blocked profile."""

    repo = repo.resolve()
    _normalized_repo_path(profile_inputs_path, "profile-input path")
    _normalized_repo_path(prereg_path, "preregistration path")
    for label, value in (
        ("spec commit", spec_commit_sha),
        ("preregistration commit", prereg_commit_sha),
    ):
        if not _COMMIT.fullmatch(value):
            raise U7ContractError(f"{label} must be an exact lowercase Git commit")
    profile_inputs_payload = git_show(repo, spec_commit_sha, profile_inputs_path)
    profile_inputs = Round6U7r2ProfileInputs.model_validate_json(profile_inputs_payload)
    if profile_inputs_payload != canonical_document_bytes(profile_inputs):
        raise U7ContractError("committed U7 profile inputs are noncanonical")
    if (repo / profile_inputs_path).read_bytes() != profile_inputs_payload:
        raise U7ContractError("runtime U7 profile inputs differ from their governing commit")

    verify_ancestor(repo, profile_inputs.implementation_commit_sha, spec_commit_sha)
    if profile_inputs.implementation_commit_sha == spec_commit_sha:
        raise U7ContractError("implementation must strictly predate the U7 spec")
    verify_ancestor(repo, spec_commit_sha, prereg_commit_sha)
    prereg_payload = git_show(repo, prereg_commit_sha, prereg_path)
    if (repo / prereg_path).read_bytes() != prereg_payload:
        raise U7ContractError("runtime preregistration differs from its governing commit")

    pinned_payloads = {}
    for pin in (
        profile_inputs.experiment_spec,
        profile_inputs.schedule,
        profile_inputs.apparatus_smoke_prompt,
        profile_inputs.apparatus_smoke_gold,
    ):
        pinned_payloads[pin.path] = _require_git_pin(
            repo, spec_commit_sha, pin.path, pin.sha256, pin.size_bytes
        )
    from .experiment_spec import Round6ExperimentSpec

    spec_payload = pinned_payloads[profile_inputs.experiment_spec.path]
    spec = Round6ExperimentSpec.model_validate_json(spec_payload)
    if (
        spec_payload != canonical_document_bytes(spec)
        or spec.digest() != profile_inputs.experiment_spec_semantic_sha256
    ):
        raise U7ContractError("committed experiment spec differs from its semantic freeze pin")

    return assemble_u7_experiment_profile(
        profile_inputs,
        spec_commit_sha=spec_commit_sha,
        prereg_path=prereg_path,
        prereg_commit_sha=prereg_commit_sha,
        prereg_payload=prereg_payload,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--profile-inputs-path", default=PROFILE_INPUTS_PATH)
    parser.add_argument("--spec-commit", required=True)
    parser.add_argument("--prereg-path", required=True)
    parser.add_argument("--prereg-commit", required=True)
    parser.add_argument("--output", type=Path, default=Path(PROFILE_PATH))
    args = parser.parse_args()
    profile = build_u7_experiment_profile(
        repo=args.repo,
        profile_inputs_path=args.profile_inputs_path,
        spec_commit_sha=args.spec_commit,
        prereg_path=args.prereg_path,
        prereg_commit_sha=args.prereg_commit,
    )
    payload = canonical_document_bytes(profile)
    output = args.output if args.output.is_absolute() else args.repo / args.output
    _publish_immutable_bytes(output, payload)
    print(f"U7r2 profile sha256={sha256_bytes(payload)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "PROFILE_PATH",
    "assemble_u7_experiment_profile",
    "build_u7_experiment_profile",
]
