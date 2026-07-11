import inspect
from types import SimpleNamespace

import pytest

from lab.qualification import operator
from lab.qualification.admission import AdmissionDeniedError, AdmissionPurpose


def test_operator_has_no_caller_path_override():
    assert tuple(inspect.signature(operator.load_operator_context).parameters) == (
        "expected_purpose",
    )


def test_operator_rejects_absent_request(tmp_path, monkeypatch):
    monkeypatch.setattr(operator, "DEFAULT_REQUEST_PATH", tmp_path / "missing.json")
    with pytest.raises(AdmissionDeniedError, match="absent or malformed"):
        operator.load_operator_context(expected_purpose=AdmissionPurpose.GENERATION)


def test_operator_rejects_malformed_request_before_factory(tmp_path, monkeypatch):
    path = tmp_path / "admission-request-v1.json"
    path.write_text("not-json", encoding="utf-8")
    monkeypatch.setattr(operator, "DEFAULT_REQUEST_PATH", path)
    monkeypatch.setattr(
        operator.AdmissionController,
        "from_signed_authority",
        lambda: (_ for _ in ()).throw(AssertionError("factory must not run")),
    )
    with pytest.raises(AdmissionDeniedError, match="absent or malformed"):
        operator.load_operator_context(expected_purpose=AdmissionPurpose.GENERATION)


def test_operator_rejects_purpose_mismatch_before_factory(tmp_path, monkeypatch):
    path = tmp_path / "admission-request-v1.json"
    path.write_bytes(b"canonical")
    monkeypatch.setattr(operator, "DEFAULT_REQUEST_PATH", path)
    monkeypatch.setattr(
        operator,
        "validate_canonical_bytes",
        lambda *_args: SimpleNamespace(purpose=AdmissionPurpose.TRAINING),
    )
    monkeypatch.setattr(
        operator.AdmissionController,
        "from_signed_authority",
        lambda: (_ for _ in ()).throw(AssertionError("factory must not run")),
    )
    with pytest.raises(AdmissionDeniedError, match="purpose mismatch"):
        operator.load_operator_context(expected_purpose=AdmissionPurpose.GENERATION)


def test_operator_fails_closed_when_signed_bundle_is_absent(tmp_path, monkeypatch):
    path = tmp_path / "admission-request-v1.json"
    path.write_bytes(b"canonical")
    request = SimpleNamespace(purpose=AdmissionPurpose.GENERATION)
    monkeypatch.setattr(operator, "DEFAULT_REQUEST_PATH", path)
    monkeypatch.setattr(operator, "validate_canonical_bytes", lambda *_args: request)
    monkeypatch.setattr(
        operator.AdmissionController,
        "from_signed_authority",
        lambda: (_ for _ in ()).throw(AdmissionDeniedError("signed bundle absent")),
    )
    with pytest.raises(AdmissionDeniedError, match="signed bundle absent"):
        operator.load_operator_context(expected_purpose=AdmissionPurpose.GENERATION)
