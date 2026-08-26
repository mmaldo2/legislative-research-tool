"""Must-fire tests for the U8B phase-one predecessor record."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.external_lineage_availability import (
    EXPECTED_MISSING_ARTIFACT_CODES,
    RepositoryLineageEvidenceError,
)
from lab.qualification.u8b_predecessor import (
    U8BPredecessorBlockerRecord,
    _reject_secrets,
    build_u8b_predecessor_record,
    inventory_reachable_candidate_history,
)


@pytest.fixture(scope="module")
def record() -> U8BPredecessorBlockerRecord:
    repo = Path(__file__).resolve().parents[2]
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return build_u8b_predecessor_record(repo=repo, implementation_commit_sha=head)


def _payload_with_digest(payload: dict[str, object]) -> dict[str, object]:
    payload["record_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "record_sha256"}
    )
    return payload


def _validate_json_payload(payload: dict[str, object]) -> U8BPredecessorBlockerRecord:
    return U8BPredecessorBlockerRecord.model_validate_json(
        json.dumps(_payload_with_digest(payload), sort_keys=True)
    )


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _candidate_history_repo(tmp_path: Path, relative_path: str) -> tuple[Path, Path]:
    repo = tmp_path / "history-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "u8b@example.invalid")
    _git(repo, "config", "user.name", "U8B Test")
    candidate_path = repo / relative_path
    candidate_path.parent.mkdir(parents=True)
    neutral_identity = relative_path == "lab/experiments/fresh_candidate.py"
    candidate_path.write_text(
        json.dumps(
            {
                "round": 6,
                "candidate_id": "fresh-20260716" if neutral_identity else "round6-candidate",
                "immutable_weight_sha256": "a" * 64,
                "provider_sampler_path": (
                    "tinker://opaque-run/sampler_weights/ep3"
                    if neutral_identity
                    else "tinker://run/sampler_weights/candidate"
                ),
            }
        ),
        encoding="utf-8",
    )
    _git(repo, "add", candidate_path.relative_to(repo).as_posix())
    _git(repo, "commit", "-m", "add unexpected candidate")
    return repo, candidate_path


def test_record_selects_stopping_decision_a_and_preserves_all_authority_blocks(
    record: U8BPredecessorBlockerRecord,
) -> None:
    assert record.decision == "A_no_exact_fresh_candidate"
    assert record.predecessor.decision == "fresh_candidate_creation_is_smallest_unmet_predecessor"
    assert record.fresh_round6_candidate_exists is False
    assert record.u8b_complete is False
    assert record.u8_status == "DRAFT/BLOCKED"
    assert record.claim_eligible is False
    assert record.round6_execution_authorized is False
    assert record.u8c_freeze_or_execution_authorized is False
    assert record.u9_started is False
    assert record.provider_calls == 0
    assert record.paid_cost_usd == 0.0


def test_evidence_matrix_is_exactly_the_ten_missing_propositions(
    record: U8BPredecessorBlockerRecord,
) -> None:
    assert tuple(row.reason for row in record.evidence_matrix) == EXPECTED_MISSING_ARTIFACT_CODES
    assert len(record.evidence_matrix) == 10
    assert all(
        row.evidence_class == "committed_absence_observation" for row in record.evidence_matrix
    )
    assert all(row.authenticates_exact_candidate is False for row in record.evidence_matrix)
    assert all(
        row.authorized_external_operation == "none_no_candidate"
        for row in record.evidence_matrix
    )
    assert all(row.transmitted_data == "none" for row in record.evidence_matrix)
    assert all(row.expected_cost_usd == 0.0 for row in record.evidence_matrix)
    assert all(row.verdict == "missing_predecessor" for row in record.evidence_matrix)


def test_provider_contract_conclusion_is_scoped_and_not_an_impossibility_claim(
    record: U8BPredecessorBlockerRecord,
) -> None:
    assert record.provider_contract.status == "not_satisfiable_from_publicly_documented_interface"
    assert record.provider_contract.provider_impossibility_claimed is False
    assert record.provider_contract.provider_confirmation_or_authority_revision_required is True
    observations = {item.code: item for item in record.provider_capability_observations}
    assert observations["checkpoint_path_and_metadata_surface"].status == (
        "documented_partial_support"
    )
    assert observations["sampler_binding_introspection_surface"].status == (
        "documented_partial_support"
    )
    assert observations["provider_signed_lineage_surface"].status == "not_publicly_documented"
    assert observations["explicit_no_fallback_surface"].status == "not_publicly_documented"


def test_installed_sdk_observation_is_read_only_and_content_bound(
    record: U8BPredecessorBlockerRecord,
) -> None:
    sdk = record.installed_sdk_observation
    assert sdk.package == "tinker"
    assert sdk.provider_calls == 0
    assert sdk.authenticated is False
    assert len(sdk.files) == 8
    assert all(item.size_bytes > 0 and len(item.sha256) == 64 for item in sdk.files)


def test_record_has_a_canonical_round_trip(record: U8BPredecessorBlockerRecord) -> None:
    payload = canonical_json_bytes(record)
    assert U8BPredecessorBlockerRecord.from_canonical_bytes(payload) == record
    noncanonical = json.dumps(record.model_dump(mode="json"), indent=2).encode("utf-8")
    with pytest.raises(ValueError, match="noncanonical"):
        U8BPredecessorBlockerRecord.from_canonical_bytes(noncanonical)


def test_committed_blocker_is_canonical_and_rebuilds_from_its_bound_commit() -> None:
    root = Path(__file__).resolve().parents[2]
    payload = (
        root / "lab" / "qualification" / "specs" / "u8b_predecessor_blocker.json"
    ).read_bytes()
    stored = U8BPredecessorBlockerRecord.from_canonical_bytes(payload)
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", stored.implementation_commit_sha, "HEAD"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    rebuilt = build_u8b_predecessor_record(
        repo=root,
        implementation_commit_sha=stored.implementation_commit_sha,
        allow_ancestor_commit=True,
    )
    assert canonical_json_bytes(rebuilt) == payload


@pytest.mark.parametrize(
    "relative_path",
    (
        "unexpected/round6-candidate.json",
        "unexpected/round6_candidate.py",
        "unexpected/round6-candidate",
        "lab/qualification/round6_candidate_registry.py",
        "lab/experiments/fresh_candidate.py",
    ),
)
def test_unexpected_path_candidate_fires(tmp_path: Path, relative_path: str) -> None:
    repo, _ = _candidate_history_repo(tmp_path, relative_path)
    with pytest.raises(RepositoryLineageEvidenceError, match="candidate-like Round-6"):
        inventory_reachable_candidate_history(
            repo=repo,
            implementation_commit_sha=_git(repo, "rev-parse", "HEAD"),
        )


@pytest.mark.parametrize(
    "relative_path",
    (
        "unexpected/round6-candidate.json",
        "unexpected/round6_candidate.py",
        "unexpected/round6-candidate",
        "lab/qualification/round6_candidate_registry.py",
        "lab/experiments/fresh_candidate.py",
    ),
)
def test_deleted_historical_candidate_still_fires(
    tmp_path: Path,
    relative_path: str,
) -> None:
    repo, candidate_path = _candidate_history_repo(tmp_path, relative_path)
    candidate_path.unlink()
    _git(repo, "add", candidate_path.relative_to(repo).as_posix())
    _git(repo, "commit", "-m", "delete unexpected candidate")
    with pytest.raises(RepositoryLineageEvidenceError, match="candidate-like Round-6"):
        inventory_reachable_candidate_history(
            repo=repo,
            implementation_commit_sha=_git(repo, "rev-parse", "HEAD"),
        )


def test_deleting_one_matrix_row_fires_even_after_rehash(
    record: U8BPredecessorBlockerRecord,
) -> None:
    payload = record.model_dump(mode="json")
    payload["evidence_matrix"] = payload["evidence_matrix"][:-1]
    with pytest.raises(ValidationError, match="evidence matrix differs"):
        _validate_json_payload(payload)


def test_substituting_a_local_basis_hash_fires_even_after_rehash(
    record: U8BPredecessorBlockerRecord,
) -> None:
    payload = record.model_dump(mode="json")
    payload["evidence_matrix"][0]["local_basis_sha256s"][0] = "0" * 64
    with pytest.raises(ValidationError, match="differs from its repository observation"):
        _validate_json_payload(payload)


def test_false_u8b_promotion_is_rejected(record: U8BPredecessorBlockerRecord) -> None:
    payload = record.model_dump(mode="json")
    payload["u8b_complete"] = True
    payload["round6_execution_authorized"] = True
    with pytest.raises(ValidationError):
        _validate_json_payload(payload)


def test_sdk_file_inventory_substitution_is_rejected(
    record: U8BPredecessorBlockerRecord,
) -> None:
    payload = record.model_dump(mode="json")
    payload["installed_sdk_observation"]["files"][0]["path"] = "tinker/substituted.py"
    with pytest.raises(ValidationError, match="SDK file inventory differs"):
        _validate_json_payload(payload)


def test_sdk_content_substitution_is_rejected_even_after_rehash(
    record: U8BPredecessorBlockerRecord,
) -> None:
    payload = record.model_dump(mode="json")
    payload["installed_sdk_observation"]["files"][0]["sha256"] = "0" * 64
    with pytest.raises(ValidationError, match="SDK content differs"):
        _validate_json_payload(payload)


def test_candidate_creation_capture_substitution_is_rejected(
    record: U8BPredecessorBlockerRecord,
) -> None:
    payload = record.model_dump(mode="json")
    payload["predecessor"]["evidence_to_capture_during_authorized_creation"][0] = "substituted"
    with pytest.raises(ValidationError, match="evidence requirements differ"):
        _validate_json_payload(payload)


def test_provider_contract_surface_substitution_is_rejected(
    record: U8BPredecessorBlockerRecord,
) -> None:
    payload = record.model_dump(mode="json")
    payload["provider_contract"]["undocumented_required_surfaces"][0] = "substituted"
    with pytest.raises(ValidationError, match="surface inventory differs"):
        _validate_json_payload(payload)


def test_durable_record_secret_guard_fires() -> None:
    with pytest.raises(ValueError, match="secret material"):
        _reject_secrets({"accidental": "Bearer abcdefghijklmnopqrstuvwxyz"})
