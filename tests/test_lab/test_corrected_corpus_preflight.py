from __future__ import annotations

from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.corrected_corpus_preflight import (
    CLEAN_REQUIRED_SOURCE_IDS,
    CorrectedCorpusPreflight,
    build_corrected_corpus_preflight,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def record(repo: Path):
    return build_corrected_corpus_preflight(repo)


def test_unauthenticated_raw_sources_fail_before_reconstruction(record) -> None:
    assert record.required_sources_exist is True
    assert record.raw_sources_authenticated is False
    assert record.reconstruction_attempted is False
    assert record.corrected_retained_rows is None
    assert record.corrected_rejected_rows is None
    assert record.corrected_shortfalls is None
    assert record.status == "DRAFT/BLOCKED"
    assert record.blockers == (
        "raw_sources_lack_preexisting_committed_hash_authority",
        "trace_to_repetition_and_message_stream_binding_is_unauthenticated",
        "pairwise_target_authority_is_ambiguous",
    )


def test_every_required_source_is_observed_but_never_relabelled_authenticated(record) -> None:
    clean = {item.source_id: item for item in record.sources if item.classification == "clean"}
    assert set(clean) == set(CLEAN_REQUIRED_SOURCE_IDS)
    assert all(item.trace_rows == item.stream_rows for item in clean.values())
    assert all(item.preexisting_committed_hash_binding is False for item in record.sources)
    assert all(item.trace_stream_row_binding_authenticated is False for item in record.sources)
    assert all(item.observed_hash_is_posthoc_local_only is True for item in record.sources)


def test_legacy_counts_are_explicitly_non_corrected(record) -> None:
    assert record.legacy_accounting_status == "historical_only_not_corrected_outcome"
    assert sum(item.retained_rows for item in record.legacy_accounting) == 1224
    assert sum(item.rejected_rows for item in record.legacy_accounting) == 324
    assert record.pairwise_target_interpretation == "unresolved_do_not_silently_choose"


def test_corpus_preflight_is_byte_deterministic_and_zero_cost(
    repo: Path, record
) -> None:
    first = record
    second = build_corrected_corpus_preflight(repo)
    assert canonical_json_bytes(first) == canonical_json_bytes(second)
    assert first.provider_calls == 0
    assert first.actual_cost_usd == 0.0
    assert first.shortfall_generation_authorized is False
    assert first.training_authorized is False


def test_committed_corpus_preflight_is_exact(repo: Path, record) -> None:
    stored = (repo / "lab/qualification/specs/u8b_corrected_corpus_preflight.json").read_bytes()
    assert stored == canonical_json_bytes(record)
    assert CorrectedCorpusPreflight.model_validate_json(stored) == record


def test_rehashed_raw_source_substitution_is_rejected(record) -> None:
    payload = record.model_dump(mode="json")
    payload["sources"][0]["trace_sha256"] = "f" * 64
    payload["record_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "record_sha256"}
    )
    with pytest.raises(ValueError, match="frozen local observations"):
        CorrectedCorpusPreflight.model_validate_json(canonical_json_bytes(payload))
