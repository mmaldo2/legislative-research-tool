"""Deterministic, non-certifying U8 blocked-status evidence."""

from __future__ import annotations

import json
import subprocess
import tempfile
import zipfile
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from . import corrected_challenges
from .canaries import run_u8_canaries
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .corrected_challenge_scoring import score_corrected_challenges
from .external_lineage_availability import (
    EXPECTED_MISSING_ARTIFACT_CODES,
    assess_u8_external_lineage_availability,
)
from .models import AuthorityModel
from .round6_row_verification import (
    Round6RowVerificationError,
    verify_round6_qualification_rows,
)
from .store import LocalAuthorityStore
from .verify_u7_experiment_contract import (
    restore_u7_delta_bundle,
    verify_u7_evidence_root,
)

U7_AUTHORITY_COMMIT = "053b7c18d70b7b915b0299fa4bb6e4c1752678fd"
U7_EVIDENCE_COMMIT = "2c5474fc45118b283a0118c0c7bc06cebfbabcc1"
U7_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u7r2_draft.json"
U7_ROOT_SHA256 = "28d5f01e607bf964ad7659e3b613db7a305260b6fecd58e67572a905993ece81"
U7_MANIFEST_SHA256 = "2a065426f343d29e27bdd782ab76931fc81e6b7b902064c51d219d2703e27605"
U7_DELTA_PATH = "lab/qualification/portable/phase1_pairwise2_u7r2_delta.zip"
U7_DELTA_SHA256 = "33c370e1cdf06b74d8cfbc1b0e28702956aba2e57a0db57da2278dee7e0e19ad"

U8_PREREG_COMMIT = "5bb6ad2bdf60676262174d5b00de290707961a11"
U8_CORRECTION_COMMIT = "7cbbdb5df8c1e404e1c27f18475cc88daf1d4a9e"
U8_CHALLENGE_AUTHORITY_COMMIT = "b80ec99c635d616c7a3a005e325e44a1b0cd64b7"
U8_CHECKER_COMMIT = "f212b73f6177a180591f86046f0afe196d59be4e"
U8_CHALLENGE_REVEAL_COMMIT = "44011f7fb55cc84e5b8d0196f95aef14c3fc1092"

BLOCKERS = (
    "scenario_specific_production_evidence_missing",
    "production_mutation_evidence_missing",
    "authenticated_real_381_row_verifier_missing",
    "external_adapter_lineage_completeness_unverified",
    "independent_reviewer_approvals_missing",
)

_SOURCE_PATHS = (
    "lab/qualification/canaries.py",
    "lab/qualification/corrected_challenge_scoring.py",
    "lab/qualification/corrected_challenges.py",
    "lab/qualification/external_lineage_availability.py",
    "lab/qualification/round6_row_verification.py",
    "lab/qualification/u8_blocked_status.py",
)
_FREEZE_PATH = "lab/qualification/challenges/corrected_v2/u8-blinded-challenge-freeze-v2.json"
_ONTOLOGY_PATH = "lab/qualification/specs/u8_blinded_challenge_ontology_v2.json"
_REVEAL_PATH = "lab/qualification/specs/u8_blinded_challenge_reveal_v2.json"


class U7AdoptedAuthority(AuthorityModel):
    authority_commit_sha: Literal[U7_AUTHORITY_COMMIT] = U7_AUTHORITY_COMMIT
    root_path: Literal[U7_ROOT_PATH] = U7_ROOT_PATH
    root_sha256: Literal[U7_ROOT_SHA256] = U7_ROOT_SHA256
    manifest_sha256: Literal[U7_MANIFEST_SHA256] = U7_MANIFEST_SHA256
    delta_path: Literal[U7_DELTA_PATH] = U7_DELTA_PATH
    delta_sha256: Literal[U7_DELTA_SHA256] = U7_DELTA_SHA256
    manifest_present_in_delta: Literal[True] = True


class U8OrderingEvidence(AuthorityModel):
    prereg_commit_sha: Literal[U8_PREREG_COMMIT] = U8_PREREG_COMMIT
    correction_commit_sha: Literal[U8_CORRECTION_COMMIT] = U8_CORRECTION_COMMIT
    challenge_authority_commit_sha: Literal[U8_CHALLENGE_AUTHORITY_COMMIT] = (
        U8_CHALLENGE_AUTHORITY_COMMIT
    )
    checker_commit_sha: Literal[U8_CHECKER_COMMIT] = U8_CHECKER_COMMIT
    reveal_commit_sha: Literal[U8_CHALLENGE_REVEAL_COMMIT] = U8_CHALLENGE_REVEAL_COMMIT
    ordering_verified: Literal[True] = True


class U8Verdicts(AuthorityModel):
    every_required_canary_classified_exactly: Literal[False] = False
    every_targeted_mutation_killed: Literal[False] = False
    every_corrected_challenge_rejected_for_expected_reason: Literal[True] = True
    challenge_label_leakage_excluded: Literal[True] = True
    external_adapter_lineage_complete: Literal[False] = False
    u8_complete: Literal[False] = False
    u9_remains_required: Literal[True] = True
    reconstruction_provider_or_paid_call_occurred: Literal[False] = False
    u8_global_provider_call_status: Literal["not_authenticated_by_local_record"] = (
        "not_authenticated_by_local_record"
    )
    round6_execution_authorized: Literal[False] = False
    claim_eligible: Literal[False] = False


class U8BlockedStatus(AuthorityModel):
    schema_version: Literal["u8-blocked-status/v1"] = "u8-blocked-status/v1"
    implementation_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    status: Literal["blocked"] = "blocked"
    qualification_state: Literal["draft"] = "draft"
    adopted_u7: U7AdoptedAuthority
    ordering: U8OrderingEvidence
    canary_report_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    required_canary_count: Literal[34] = 34
    exactly_classified_canary_count: Literal[0] = 0
    mutation_report_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    required_mutation_count: Literal[29] = 29
    killed_mutation_count: Literal[0] = 0
    challenge_score_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_challenge_expected_count: Literal[8] = 8
    corrected_challenge_exact_count: Literal[8] = 8
    external_lineage_assessment_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    external_lineage_missing_artifact_codes: tuple[str, ...]
    row_verifier_status: Literal["unavailable"] = "unavailable"
    row_verifier_reason: Literal[
        "qualification row verification is unavailable until simulated turns, billing, "
        "calls, and receipts have a structurally distinct provenance schema"
    ]
    blockers: tuple[str, ...]
    reconstruction_provider_calls: Literal[0] = 0
    reconstruction_paid_cost_usd: Literal[0.0] = 0.0
    verdicts: U8Verdicts
    status_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact_blocked_record(self) -> U8BlockedStatus:
        if self.blockers != BLOCKERS:
            raise ValueError("U8 blocker population differs")
        if self.external_lineage_missing_artifact_codes != EXPECTED_MISSING_ARTIFACT_CODES:
            raise ValueError("external-lineage missing-artifact population differs")
        payload = self.model_dump(mode="json", exclude={"status_sha256"})
        if self.status_sha256 != sha256_digest(payload):
            raise ValueError("U8 blocked-status digest differs")
        return self


def _git(repo: Path, *arguments: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=True,
        capture_output=True,
    )
    return result.stdout


def _git_show(repo: Path, commit: str, path: str) -> bytes:
    return _git(repo, "show", f"{commit}:{path}")


def _require_ancestor(repo: Path, earlier: str, later: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", earlier, later],
        check=True,
        capture_output=True,
    )


def _require_tracked_worktree_clean(repo: Path) -> None:
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("U8 status reconstruction requires a clean tracked worktree")


def _require_paths_at_commit(repo: Path, commit: str, paths: tuple[str, ...]) -> None:
    for path in paths:
        if (repo / path).read_bytes() != _git_show(repo, commit, path):
            raise ValueError(f"U8 authority path differs from governing commit: {path}")


def _adopt_u7(repo: Path) -> U7AdoptedAuthority:
    root_payload = _git_show(repo, U7_AUTHORITY_COMMIT, U7_ROOT_PATH)
    delta_payload = _git_show(repo, U7_AUTHORITY_COMMIT, U7_DELTA_PATH)
    if sha256_bytes(root_payload) != U7_ROOT_SHA256:
        raise ValueError("adopted U7 root identity differs")
    if sha256_bytes(delta_payload) != U7_DELTA_SHA256:
        raise ValueError("adopted U7 delta identity differs")
    root = json.loads(root_payload)
    manifest = root.get("evidence_manifest")
    if not isinstance(manifest, dict) or manifest.get("sha256") != U7_MANIFEST_SHA256:
        raise ValueError("adopted U7 manifest reference differs")
    member = f"sha256/{U7_MANIFEST_SHA256[:2]}/{U7_MANIFEST_SHA256}"
    with zipfile.ZipFile(BytesIO(delta_payload)) as archive:
        manifest_payload = archive.read(member)
    if sha256_bytes(manifest_payload) != U7_MANIFEST_SHA256:
        raise ValueError("adopted U7 manifest bytes differ")
    if manifest.get("size_bytes") != len(manifest_payload):
        raise ValueError("adopted U7 manifest size differs")
    with tempfile.TemporaryDirectory() as raw:
        store = LocalAuthorityStore(Path(raw) / "store")
        root_path = repo / U7_ROOT_PATH
        delta_path = repo / U7_DELTA_PATH
        restore_u7_delta_bundle(delta_path, store, root_path)
        verified_root, verified_manifest = verify_u7_evidence_root(
            root_path,
            store,
            repo=repo,
            evidence_commit_sha=U7_EVIDENCE_COMMIT,
            bundle_path=delta_path,
            committed_root_path=Path(U7_ROOT_PATH),
            committed_bundle_path=Path(U7_DELTA_PATH),
        )
    if verified_root.model_dump(mode="json") != root or verified_manifest.model_dump(
        mode="json"
    ) != json.loads(manifest_payload):
        raise ValueError("strict U7 closure verification differs from adopted authority")
    return U7AdoptedAuthority()


def _ordering(repo: Path, implementation_commit_sha: str) -> U8OrderingEvidence:
    chain = (
        U7_AUTHORITY_COMMIT,
        U8_PREREG_COMMIT,
        U8_CORRECTION_COMMIT,
        U8_CHALLENGE_AUTHORITY_COMMIT,
        U8_CHECKER_COMMIT,
        U8_CHALLENGE_REVEAL_COMMIT,
        implementation_commit_sha,
    )
    for earlier, later in pairwise(chain):
        _require_ancestor(repo, earlier, later)
    return U8OrderingEvidence()


def _challenge_score(repo: Path, implementation_commit_sha: str):
    freeze_payload = _git_show(repo, U8_CHALLENGE_AUTHORITY_COMMIT, _FREEZE_PATH)
    freeze = json.loads(freeze_payload)
    package_paths = tuple(
        f"lab/qualification/challenges/corrected_v2/{item['path']}" for item in freeze["packages"]
    )
    _require_paths_at_commit(
        repo,
        U8_CHALLENGE_AUTHORITY_COMMIT,
        (_FREEZE_PATH, _ONTOLOGY_PATH) + package_paths,
    )
    _require_paths_at_commit(
        repo,
        U8_CHECKER_COMMIT,
        ("lab/qualification/corrected_challenges.py",),
    )
    _require_paths_at_commit(
        repo,
        U8_CHALLENGE_REVEAL_COMMIT,
        (
            _REVEAL_PATH,
            "lab/qualification/corrected_challenge_scoring.py",
            "lab/qualification/canonical.py",
            "lab/qualification/models.py",
        ),
    )
    _require_paths_at_commit(repo, implementation_commit_sha, _SOURCE_PATHS)
    observed = corrected_challenges.check_corrected_challenges(
        package_dir=repo / "lab/qualification/challenges/corrected_v2",
        freeze_path=repo / _FREEZE_PATH,
        ontology_path=repo / _ONTOLOGY_PATH,
    )
    return score_corrected_challenges(
        reveal_payload=_git_show(repo, U8_CHALLENGE_REVEAL_COMMIT, _REVEAL_PATH),
        freeze_payload=freeze_payload,
        expected_checker_commit=U8_CHECKER_COMMIT,
        observed=observed,
    )


def build_u8_blocked_status(*, repo: Path, implementation_commit_sha: str) -> U8BlockedStatus:
    """Recompute the exact honest U8 blocked verdict from committed local evidence."""

    repo = repo.resolve()
    head = _git(repo, "rev-parse", "HEAD").decode("ascii").strip()
    if head != implementation_commit_sha:
        raise ValueError("U8 implementation authority must equal current HEAD")
    _require_tracked_worktree_clean(repo)
    adopted_u7 = _adopt_u7(repo)
    ordering = _ordering(repo, implementation_commit_sha)
    challenge_score = _challenge_score(repo, implementation_commit_sha)
    if not challenge_score.all_exact or challenge_score.label_leakage_detected:
        raise ValueError("corrected blinded challenges do not exactly satisfy authority")

    canary_report = run_u8_canaries()
    if canary_report.complete or canary_report.qualification_evidence_permitted:
        raise ValueError("development canary inventory was promoted without governed evidence")
    lineage = assess_u8_external_lineage_availability(
        repo=repo,
        verifier_implementation_commit_sha=implementation_commit_sha,
    )
    try:
        verify_round6_qualification_rows()
    except Round6RowVerificationError as exc:
        row_reason = str(exc)
    else:
        raise ValueError("qualification row verifier unexpectedly admitted evidence")

    values = {
        "schema_version": "u8-blocked-status/v1",
        "implementation_commit_sha": implementation_commit_sha,
        "status": "blocked",
        "qualification_state": "draft",
        "adopted_u7": adopted_u7,
        "ordering": ordering,
        "canary_report_sha256": canary_report.report_sha256,
        "required_canary_count": len(canary_report.scenarios),
        "exactly_classified_canary_count": sum(item.matched for item in canary_report.scenarios),
        "mutation_report_sha256": sha256_digest(canary_report.mutations),
        "required_mutation_count": len(canary_report.mutations),
        "killed_mutation_count": sum(item.killed for item in canary_report.mutations),
        "challenge_score_sha256": sha256_digest(challenge_score),
        "corrected_challenge_expected_count": challenge_score.expected_count,
        "corrected_challenge_exact_count": challenge_score.exact_count,
        "external_lineage_assessment_sha256": lineage.assessment_sha256,
        "external_lineage_missing_artifact_codes": lineage.missing_artifact_codes,
        "row_verifier_status": "unavailable",
        "row_verifier_reason": row_reason,
        "blockers": BLOCKERS,
        "reconstruction_provider_calls": 0,
        "reconstruction_paid_cost_usd": 0.0,
        "verdicts": U8Verdicts(),
    }
    status = U8BlockedStatus(**values, status_sha256=sha256_digest(values))
    _require_tracked_worktree_clean(repo)
    return status


def verify_u8_blocked_status(
    payload: bytes, *, repo: Path, implementation_commit_sha: str
) -> U8BlockedStatus:
    observed = U8BlockedStatus.model_validate_json(payload)
    expected = build_u8_blocked_status(
        repo=repo,
        implementation_commit_sha=implementation_commit_sha,
    )
    if observed != expected or payload != canonical_json_bytes(expected):
        raise ValueError("U8 blocked-status bytes differ from deterministic reconstruction")
    return observed


__all__ = [
    "BLOCKERS",
    "U8BlockedStatus",
    "U8OrderingEvidence",
    "U8Verdicts",
    "build_u8_blocked_status",
    "verify_u8_blocked_status",
]
