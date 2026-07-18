from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.u8b_checkpoint_selection_finalize import _candidate_from_core
from lab.qualification.u8b_selection_recertification_v3 import V3_ARCHIVE_PATH
from lab.qualification.u8b_v3_verifier_decoder_correction import (
    SPEC_PATH,
    V3VerifierDecoderCorrection,
    build_decoder_correction,
    decode_support_candidate_json,
)

REPO = Path(__file__).resolve().parents[2]


def test_json_mode_decoder_repairs_only_list_to_tuple_conversion() -> None:
    with zipfile.ZipFile(REPO / V3_ARCHIVE_PATH) as archive:
        line = archive.read("support_candidates.jsonl").splitlines()[0]
    row = json.loads(line)
    with pytest.raises(ValidationError, match="valid tuple"):
        _candidate_from_core(row)
    decoded = decode_support_candidate_json(line)
    assert decoded.candidate_id == row["candidate_id"]
    assert decoded.model_dump(mode="json", exclude={"determining_evidence_sha256"}) == row
    assert decoded.determining_evidence_sha256 == sha256_bytes(b"")


def test_decoder_correction_is_exact_and_binds_immutable_artifact() -> None:
    stored = REPO / SPEC_PATH
    record = build_decoder_correction(REPO)
    assert stored.read_bytes() == canonical_json_bytes(record)
    assert V3VerifierDecoderCorrection.model_validate_json(stored.read_bytes()) == record
    assert record.artifact_rebuilt is False
    assert record.artifact_bytes_changed is False
    assert record.selection_changed is False
    assert record.predicates_changed is False
    assert record.provider_calls == record.model_calls == record.training_calls == 0
