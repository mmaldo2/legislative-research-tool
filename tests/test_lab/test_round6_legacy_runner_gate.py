import json
from types import SimpleNamespace

import pytest

from lab.ablation import _reject_round6_on_legacy_matrix_runner
from lab.qualification.canonical import sha256_bytes
from lab.qualification.models import ArtifactRef


def _authority(tmp_path, payload, *, uri="spec.json", request_hash=None, ref_hash=None):
    ref_hash = ref_hash or sha256_bytes(payload)
    ref = ArtifactRef(uri=uri, sha256=ref_hash, size_bytes=len(payload))
    request = SimpleNamespace(
        input_artifacts=(ref,),
        experiment_spec_hash=request_hash or ref_hash,
    )
    return (
        SimpleNamespace(workspace_root=tmp_path.resolve()),
        SimpleNamespace(request=request),
        ref,
    )


def _snapshot(monkeypatch, payload, expected_path, calls):
    def snapshot(controller, decision, paths):
        calls.append((controller, decision, paths))
        assert paths == (expected_path,)
        return {expected_path: payload}

    monkeypatch.setattr("lab.qualification.admission.snapshot_input_artifacts", snapshot)


def test_exact_u7r2_spec_is_rejected_at_the_pre_runner_gate(tmp_path, monkeypatch):
    payload = json.dumps({"schema_version": "round6-experiment-contract/u7r2"}).encode()
    controller, decision, _ref = _authority(tmp_path, payload)
    expected_path = tmp_path.resolve() / "spec.json"
    calls = []
    _snapshot(monkeypatch, payload, expected_path, calls)

    with pytest.raises(RuntimeError, match="cannot execute through.*legacy matrix runner"):
        _reject_round6_on_legacy_matrix_runner(controller, decision)

    # The direct gate has no runner/provider dependency; rejection follows its sole snapshot.
    assert len(calls) == 1


def test_u7r2_spec_hash_mismatch_is_loud(tmp_path, monkeypatch):
    payload = b'{"schema_version":"round6-experiment-contract/u7r2"}'
    controller, decision, _ref = _authority(
        tmp_path,
        payload,
        request_hash="f" * 64,
    )
    expected_path = tmp_path.resolve() / "spec.json"
    _snapshot(monkeypatch, payload, expected_path, [])

    with pytest.raises(RuntimeError, match="spec bytes differ from the request identity"):
        _reject_round6_on_legacy_matrix_runner(controller, decision)


@pytest.mark.parametrize(
    "payload",
    [
        b'{"schema_version":"some-other-experiment/v1"}',
        b'{"schema_version":"round6-experiment-contract/u7r1"}',
    ],
)
def test_unrelated_inputs_do_not_trigger_the_round6_kill_switch(tmp_path, monkeypatch, payload):
    controller, decision, _ref = _authority(tmp_path, payload)
    expected_path = tmp_path.resolve() / "spec.json"
    _snapshot(monkeypatch, payload, expected_path, [])

    _reject_round6_on_legacy_matrix_runner(controller, decision)


def test_non_object_admitted_experiment_spec_fails_closed(tmp_path, monkeypatch):
    payload = b'["ordinary", "non-spec", "input"]'
    controller, decision, _ref = _authority(tmp_path, payload)
    expected_path = tmp_path.resolve() / "spec.json"
    _snapshot(monkeypatch, payload, expected_path, [])

    with pytest.raises(RuntimeError, match="inspectable JSON object"):
        _reject_round6_on_legacy_matrix_runner(controller, decision)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b'{"schema_version":', "inspect|malformed"),
        (
            b" " * 2_000_001 + b'{"schema_version":"round6-experiment-contract/u7r2"}',
            "inspect|large|size",
        ),
    ],
    ids=("malformed", "oversized"),
)
def test_uninspectable_admitted_spec_fails_closed(tmp_path, monkeypatch, payload, message):
    controller, decision, _ref = _authority(tmp_path, payload)
    expected_path = tmp_path.resolve() / "spec.json"
    _snapshot(monkeypatch, payload, expected_path, [])

    with pytest.raises(RuntimeError, match=message):
        _reject_round6_on_legacy_matrix_runner(controller, decision)


def test_nonlocal_admitted_spec_cannot_bypass_the_legacy_gate(tmp_path, monkeypatch):
    payload = b'{"schema_version":"round6-experiment-contract/u7r2"}'
    controller, decision, _ref = _authority(
        tmp_path,
        payload,
        uri="https://example.invalid/round6-spec.json",
    )

    def snapshot_must_not_run(*_args, **_kwargs):
        raise AssertionError("nonlocal evidence must not be silently snapshotted as local")

    monkeypatch.setattr(
        "lab.qualification.admission.snapshot_input_artifacts", snapshot_must_not_run
    )
    with pytest.raises(RuntimeError, match="local|inspect|legacy"):
        _reject_round6_on_legacy_matrix_runner(controller, decision)
