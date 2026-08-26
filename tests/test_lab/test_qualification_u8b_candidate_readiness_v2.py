from __future__ import annotations

import copy
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8b_candidate_readiness_v2 import (
    SPEC_PATH,
    U8BCandidateReadinessV2,
    build_prereg,
    load_prereg,
    verify_inputs_ready,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def record(repo: Path) -> U8BCandidateReadinessV2:
    return build_prereg(repo)


def test_stable_inputs_runtime_and_training_configuration_are_exact(record) -> None:
    assert record.selection_cases_sha256 == "683e7dd98633feb52b8dbc75ca34b2fbddf38833a64483c327bb250cb0e4a1cb"
    assert sum(x.rows or 0 for x in record.round4_corpora) == 693
    assert sum(x.n_tokens or 0 for x in record.round4_corpora) == 11_830_122
    assert record.final_training_rows == 2015
    assert record.optimizer_batches_per_epoch == 126
    assert record.checkpoint_steps == (126, 252)
    assert record.learning_rate_decimal == "0.0004905250962784578"
    assert record.maximum_final_corpus_tokens == 44_776_119
    assert record.pretopup_training_rows == 1853
    assert record.pretopup_training_tokens == 36_850_910
    assert record.topup_token_headroom == 7_925_209
    assert record.party_successor_identity_sha256 == "8e16bbcf9576d7c1fe690145b9b2cb1a0d16eb88965c2d06157ba85e7dca083b"
    assert record.party_successor_corpus.sha256 == "d7c73d1593dc51845b6f143208f18ea72294fdab3024848c37570d0eaf9c32fa"


def test_topups_are_exact_and_every_external_action_is_unauthorized(record) -> None:
    assert sum(x.rows for x in record.shortfalls) == 162
    assert sum(x.rows for x in record.shortfalls if x.generating_policy == "claude-sonnet-4-6") == 128
    assert sum(x.rows for x in record.shortfalls if x.generating_policy == "r4sft0-ep2") == 34
    assert all(not x.authorized and not x.executed for x in record.cost_categories)
    assert record.provider_calls == record.model_calls == record.training_calls == 0
    assert record.actual_cost_usd == "0.00"
    assert record.shortfall_generation_authorized is False
    assert record.training_authorized is False
    assert record.round6_execution_authorized is False
    assert record.topup_policy_implementation_bound is False
    assert record.party_self_distill_adapter_lineage_bound is False
    assert record.final_ordered_manifest_bound is False
    assert record.exact_training_invocation_bound is False
    assert "exact_final_ordered_manifest_and_batch_sequence_missing" in record.blockers


def test_stored_prereg_is_canonical_and_rebuilds(repo: Path, record) -> None:
    stored = (repo / SPEC_PATH).read_bytes()
    assert stored == canonical_json_bytes(record)
    assert load_prereg(repo) == record


def test_missing_successor_or_topup_freeze_must_refuse(repo: Path) -> None:
    with pytest.raises(ValueError, match="independent overlap verifier are not implemented"):
        verify_inputs_ready(repo)


def test_rehashed_scientific_or_authorization_mutation_must_fire(record) -> None:
    for field, value in (
        ("checkpoint_steps", [125, 250]),
        ("training_authorized", True),
        ("provider_calls", 1),
        ("topup_overlap_verifier_implemented", True),
        ("topup_policy_implementation_bound", True),
        ("final_ordered_manifest_bound", True),
        ("exact_training_invocation_bound", True),
    ):
        payload = copy.deepcopy(record.model_dump(mode="json"))
        payload[field] = value
        payload["record_sha256"] = sha256_digest({k: v for k, v in payload.items() if k != "record_sha256"})
        with pytest.raises(ValidationError):
            U8BCandidateReadinessV2.model_validate_json(canonical_json_bytes(payload))
