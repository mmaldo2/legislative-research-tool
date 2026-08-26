from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.tinker_native_lineage import (
    TinkerNativeLineageEvidence,
    build_synthetic_lineage_fixture,
    verify_tinker_native_lineage,
)
from lab.qualification.u8b_authority_correction import (
    AUTHORITY_COMMIT_SHA,
    AUTHORITY_RECORD_SHA256,
)


@pytest.fixture(scope="module")
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def synthetic(repo_root: Path) -> TinkerNativeLineageEvidence:
    return build_synthetic_lineage_fixture(
        authority_commit_sha=AUTHORITY_COMMIT_SHA,
        governed_commit_sha=AUTHORITY_COMMIT_SHA,
    )


def _mutate(evidence: TinkerNativeLineageEvidence, path: str, value: object) -> dict[str, object]:
    payload = copy.deepcopy(evidence.model_dump(mode="json"))
    cursor: object = payload
    parts = path.split(".")
    for part in parts[:-1]:
        cursor = cursor[int(part)] if part.isdigit() else cursor[part]  # type: ignore[index]
    if parts[-1].isdigit():
        cursor[int(parts[-1])] = value  # type: ignore[index]
    else:
        cursor[parts[-1]] = value  # type: ignore[index]
    payload["evidence_sha256"] = sha256_digest(
        {key: item for key, item in payload.items() if key != "evidence_sha256"}
    )
    return payload


def _rehash_journal_and_evidence(payload: dict[str, object]) -> dict[str, object]:
    journal = payload["journal"]
    assert isinstance(journal, dict)
    entries = journal["entries"]
    assert isinstance(entries, list)
    prior = "0" * 64
    for entry in entries:
        assert isinstance(entry, dict)
        entry["prior_entry_sha256"] = prior
        entry["entry_sha256"] = sha256_digest(
            {key: value for key, value in entry.items() if key != "entry_sha256"}
        )
        prior = entry["entry_sha256"]
    journal["journal_sha256"] = sha256_digest(
        {key: value for key, value in journal.items() if key != "journal_sha256"}
    )
    payload["evidence_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "evidence_sha256"}
    )
    return payload


def test_synthetic_fixture_can_never_produce_a_real_verified_receipt(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    assessment = verify_tinker_native_lineage(repo_root, synthetic)
    assert assessment.verdict == "SYNTHETIC/NOT_VERIFIED"
    assert assessment.real_verified_receipt is None
    assert assessment.offline_verifier_provider_calls == 0
    assert assessment.offline_verifier_cost_usd == 0.0
    assert assessment.captured_acquisition_logical_calls == 5
    assert assessment.captured_invalid_path_logical_calls == 1
    assert assessment.captured_invalid_path_model_calls == 0
    assert assessment.captured_canary_model_calls == 48
    assert assessment.captured_total_logical_calls == 54
    assert assessment.captured_total_model_calls == 48
    assert assessment.captured_cost_microusd == 1_997_429


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("candidate.candidate_role", "best_epoch"),
        ("candidate.historical_adapter_relabelled", True),
        ("candidate.training_run_id", "run-wrong"),
        ("candidate.authenticated_access_scope", "public"),
        ("candidate.training_run_preflight_id", "preflight-wrong"),
        ("candidate.training_run_is_lora", False),
        ("candidate.training_run_lora_rank", 16),
        ("candidate.training_run_corrupted", True),
        ("candidate.base_model", "Qwen/wrong"),
        ("candidate.candidate_id", "u8b-r6-wrong"),
        ("candidate.adapter_path", "latest"),
        (
            "candidate.checkpoint_path",
            "tinker://aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa:train:0/weights/u8b-r6-state-ep2",
        ),
        (
            "candidate.model_path",
            "tinker://aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa:train:0/sampler_weights/u8b-r6-ep2",
        ),
        ("archive.archive_sha256", "f" * 64),
        ("archive.size_bytes", 1),
        ("archive.retained", False),
        ("training.corpus_manifest_sha256", "f" * 64),
        ("training.configuration_sha256", "f" * 64),
        ("journal.entries.0.authenticated_context", False),
        ("journal.entries.0.sdk_version", "0.22.6"),
        ("journal.entries.0.api_identity", "unknown-api"),
        ("endpoint.base_model", "Qwen/wrong"),
        (
            "endpoint.model_path",
            "tinker://aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa:train:0/sampler_weights/u8b-r6-ep2",
        ),
        ("invalid_path.failure_observed", False),
        ("invalid_path.usable_completion_returned", True),
        ("invalid_path.base_behavior_returned", True),
        ("canaries.bound_candidate_id", "u8b-r6-wrong"),
        (
            "canaries.bound_checkpoint_path",
            "tinker://aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa:train:0/sampler_weights/u8b-r6-ep2",
        ),
        ("canaries.final_transcript_count", 47),
        ("canaries.final_model_calls", 47),
        ("canaries.total_model_calls", 49),
        ("canaries.cost_microusd", 1_997_430),
        ("canaries.distinguishes_base", False),
        ("canaries.distinguishes_substitution", False),
        ("local_evidence_represented_as_provider_signed", True),
        ("u8b_complete", True),
        ("round6_execution_authorized", True),
        ("u8c_authorized", True),
        ("u9_started", True),
    ],
)
def test_substitution_tamper_and_premature_promotion_must_fire(
    repo_root: Path,
    synthetic: TinkerNativeLineageEvidence,
    path: str,
    value: object,
) -> None:
    payload = _mutate(synthetic, path, value)
    with pytest.raises((ValueError, TypeError)):
        verify_tinker_native_lineage(repo_root, payload)


def test_replay_stale_duplicate_and_noncanonical_journal_must_fire(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    for payload in (
        _mutate(synthetic, "journal.entries.1.sequence", 0),
        _mutate(synthetic, "journal.entries.1.captured_at", "2026-07-15T23:00:00Z"),
        _mutate(synthetic, "journal.entries.1.request_nonce", "nonce-0"),
    ):
        with pytest.raises((ValueError, TypeError)):
            verify_tinker_native_lineage(repo_root, payload)


def test_canary_overlap_with_any_governed_population_must_fire(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    payload = _mutate(
        synthetic,
        "canaries.axis_sha256s.0",
        synthetic.excluded_axis_sha256s[0],
    )
    with pytest.raises((ValueError, TypeError), match="overlap"):
        verify_tinker_native_lineage(repo_root, payload)


def test_credential_shaped_durable_evidence_must_fire(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    payload = _mutate(
        synthetic,
        "journal.entries.0.endpoint_identity",
        "https://example.invalid?api_key=do-not-store",
    )
    with pytest.raises((ValueError, TypeError), match="credential"):
        verify_tinker_native_lineage(repo_root, payload)


def test_real_class_requires_real_evidence_at_every_layer(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    payload = _mutate(synthetic, "evidence_class", "real")
    with pytest.raises((ValueError, TypeError), match="synthetic"):
        verify_tinker_native_lineage(repo_root, payload)


def test_exact_correction_commit_and_hash_substitution_must_fire(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    for payload in (
        _mutate(synthetic, "authority_commit_sha", "0" * 40),
        _mutate(synthetic, "correction_record_sha256", "f" * 64),
    ):
        with pytest.raises((ValueError, TypeError)):
            verify_tinker_native_lineage(repo_root, payload)


def test_model_copy_cannot_bypass_fresh_validation(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    bypass = synthetic.model_copy(update={"evidence_class": "real"})
    with pytest.raises((ValueError, TypeError), match="synthetic"):
        verify_tinker_native_lineage(repo_root, bypass)


def test_noncanonical_lineage_bytes_must_fire(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    noncanonical = json.dumps(synthetic.model_dump(mode="json"), indent=2).encode()
    assert noncanonical != canonical_json_bytes(synthetic)
    with pytest.raises(ValueError, match="noncanonical"):
        verify_tinker_native_lineage(repo_root, noncanonical)


def test_coherently_relabelled_and_rehashed_tree_still_requires_real_authority(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    payload = copy.deepcopy(synthetic.model_dump(mode="json"))
    payload["evidence_class"] = "real"
    for layer in ("candidate", "archive", "endpoint", "invalid_path", "canaries"):
        payload[layer]["evidence_class"] = "real"  # type: ignore[index]
    journal = payload["journal"]
    journal["evidence_class"] = "real"  # type: ignore[index]
    for entry in journal["entries"]:  # type: ignore[index]
        entry["evidence_class"] = "real"
    payload["run_authority_commit_sha"] = "0" * 40
    payload["run_authority_path"] = "lab/qualification/specs/fake-run-authority.json"
    payload["run_authority_sha256"] = "f" * 64
    archive_bytes = b"retained synthetic archive"
    archive_sha = sha256_bytes(archive_bytes)
    payload["archive"]["archive_sha256"] = archive_sha  # type: ignore[index]
    payload["archive"]["size_bytes"] = len(archive_bytes)  # type: ignore[index]
    payload["archive"]["storage_key"] = f"sha256/{archive_sha[:2]}/{archive_sha}"  # type: ignore[index]
    payload["candidate"]["archive_sha256"] = archive_sha  # type: ignore[index]
    payload["candidate"]["archive_size_bytes"] = len(archive_bytes)  # type: ignore[index]
    payload = _rehash_journal_and_evidence(payload)
    with pytest.raises(ValueError, match="run authority"):
        verify_tinker_native_lineage(
            repo_root,
            payload,
            retained_archive_bytes=archive_bytes,
        )


def test_fixture_uses_real_tinker_path_shapes(
    synthetic: TinkerNativeLineageEvidence,
) -> None:
    assert ":train:0/sampler_weights/" in synthetic.candidate.model_path
    assert ":train:0/weights/" in synthetic.candidate.checkpoint_path
    assert synthetic.authority_commit_sha == AUTHORITY_COMMIT_SHA
    assert synthetic.correction_record_sha256 == AUTHORITY_RECORD_SHA256


def test_wrong_retained_archive_content_must_fire(
    repo_root: Path, synthetic: TinkerNativeLineageEvidence
) -> None:
    with pytest.raises(ValueError, match="archive content"):
        verify_tinker_native_lineage(
            repo_root, synthetic, retained_archive_bytes=b"substituted archive"
        )
