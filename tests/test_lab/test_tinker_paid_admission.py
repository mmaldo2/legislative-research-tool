"""Paid Tinker operations revalidate admission at their immediate call boundary."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.canonical import sha256_bytes
from lab.qualification.models import ArtifactRef


@pytest.fixture(autouse=True)
def _runtime_identity_bypass(monkeypatch):
    from lab.qualification import admission

    monkeypatch.setattr(
        admission,
        "enforce_runtime_components",
        lambda _controller, decision, **_kwargs: decision,
    )


class _Future:
    def __init__(self, result=None, *, path=None):
        self._result = result if result is not None else SimpleNamespace(path=path)

    def result(self):
        return self._result


def _install_fake_tinker(monkeypatch, events):
    class Training:
        def forward_backward(self, _batch, *, loss_fn):
            events.append("forward_backward")
            return _Future(SimpleNamespace(loss_fn_outputs=[]))

        def optim_step(self, _params):
            events.append("optim_step")
            return _Future(SimpleNamespace())

        def save_weights_for_sampler(self, *, name):
            events.append("save_weights")
            return _Future(path=f"tinker://{name}")

        def save_state(self, *, name):
            events.append("save_state")
            return _Future(path=f"tinker://{name}")

    training = Training()

    class Service:
        def __init__(self):
            events.append("service_client")

        def create_lora_training_client(self, **_kwargs):
            events.append("create_lora_training_client")
            return training

        def create_training_client_from_state(self, _path):
            events.append("create_training_client_from_state")
            return training

    ttypes = ModuleType("tinker.types")
    ttypes.AdamParams = lambda **kwargs: kwargs
    tinker = ModuleType("tinker")
    tinker.ServiceClient = Service
    tinker.types = ttypes
    hyperparams = ModuleType("tinker_cookbook.hyperparam_utils")
    hyperparams.get_lr = lambda _model: 1e-4
    cookbook = ModuleType("tinker_cookbook")
    monkeypatch.setitem(sys.modules, "tinker", tinker)
    monkeypatch.setitem(sys.modules, "tinker.types", ttypes)
    monkeypatch.setitem(sys.modules, "tinker_cookbook", cookbook)
    monkeypatch.setitem(sys.modules, "tinker_cookbook.hyperparam_utils", hyperparams)


def _guard_spy(monkeypatch, events, *, fail_at=None):
    from lab.qualification import admission

    calls = 0

    def enforce(_controller, decision, *, purpose):
        nonlocal calls
        calls += 1
        events.append("guard")
        if calls == fail_at:
            raise AdmissionDeniedError(f"suspended at guard {calls}")
        return decision

    monkeypatch.setattr(admission, "enforce_admission", enforce)


def _artifact(path: Path) -> ArtifactRef:
    payload = path.read_bytes()
    return ArtifactRef(
        uri=path.name,
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
        media_type="application/json",
    )


def _corpus_inputs(tmp_path: Path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text('{"messages":[]}\n', encoding="utf-8")
    manifest = tmp_path / "corpus_manifest.json"
    manifest.write_text(json.dumps({"corpus_path": corpus.name}) + "\n", encoding="utf-8")
    return manifest, corpus


def _decision(*, run_id, output_namespace, input_artifacts):
    return SimpleNamespace(
        request=SimpleNamespace(
            run_id=run_id,
            output_namespace=output_namespace,
            input_artifacts=tuple(input_artifacts),
        ),
        authorization_digest="a" * 64,
    )


def _controller(workspace_root: Path):
    return SimpleNamespace(workspace_root=workspace_root.resolve())


def _assert_every_external_call_is_immediately_guarded(events):
    external = {
        "service_client",
        "create_lora_training_client",
        "create_training_client_from_state",
        "forward_backward",
        "optim_step",
        "save_weights",
        "save_state",
    }
    for index, event in enumerate(events):
        if event in external:
            assert index > 0 and events[index - 1] == "guard", (event, events)


def test_training_input_snapshot_survives_post_verification_path_swap(tmp_path):
    from lab.experiments.tinker_runs import snapshot_corpus_inputs

    manifest, corpus = _corpus_inputs(tmp_path)
    original = corpus.read_bytes()
    decision = _decision(
        run_id="snapshot",
        output_namespace="authorized-training",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    payloads = snapshot_corpus_inputs(_controller(tmp_path), decision, manifest)
    corpus.write_bytes(b'{"messages":[{"role":"attacker"}]}\n')

    assert payloads[corpus.resolve()] == original


def test_run_sft_revalidates_before_every_training_and_save_operation(tmp_path, monkeypatch):
    from lab.experiments import tinker_runs

    events = []
    monkeypatch.chdir(tmp_path)
    manifest, corpus = _corpus_inputs(tmp_path)
    decision = _decision(
        run_id="guarded",
        output_namespace="authorized-training",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    _install_fake_tinker(monkeypatch, events)
    _guard_spy(monkeypatch, events)
    monkeypatch.setattr(
        tinker_runs,
        "load_corpus_datums",
        lambda _path, **_kwargs: ([object()], {"model": "m", "n_datums": 1, "n_tokens": 1}),
    )
    tinker_runs.run_sft(
        manifest,
        epochs=1,
        batch_size=1,
        run_name="guarded",
        admission_controller=_controller(tmp_path),
        admission_decision=decision,
    )

    _assert_every_external_call_is_immediately_guarded(events)
    result = json.loads(
        (tmp_path / "authorized-training" / "sft_guarded.json").read_text(encoding="utf-8")
    )
    assert result["admission_digest"] == decision.authorization_digest
    assert result["source_artifacts"] == [
        item.model_dump(mode="json")
        for item in sorted(decision.request.input_artifacts, key=lambda value: value.sha256)
    ]
    assert result["output_namespace"] == "authorized-training"


def test_run_sft_mid_batch_suspension_stops_before_optimizer_and_later_saves(
    tmp_path, monkeypatch
):
    from lab.experiments import tinker_runs

    events = []
    manifest, corpus = _corpus_inputs(tmp_path)
    decision = _decision(
        run_id="suspended",
        output_namespace="authorized-training",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    _install_fake_tinker(monkeypatch, events)
    # Initial, output-dir, SDK-import, client, and capability-preflight guards consume
    # the first eight checks; the ninth is immediately after forward_backward and
    # before optim_step.
    _guard_spy(monkeypatch, events, fail_at=9)
    monkeypatch.setattr(
        tinker_runs,
        "load_corpus_datums",
        lambda _path, **_kwargs: ([object()], {"model": "m", "n_datums": 1, "n_tokens": 1}),
    )

    with pytest.raises(AdmissionDeniedError, match="guard 9"):
        tinker_runs.run_sft(
            manifest,
            epochs=1,
            batch_size=1,
            run_name="suspended",
            admission_controller=_controller(tmp_path),
            admission_decision=decision,
        )

    assert "forward_backward" in events
    assert "optim_step" not in events
    assert "save_weights" not in events


def test_run_sft_rejects_moved_corpus_before_importing_tinker(tmp_path, monkeypatch):
    from lab.experiments import tinker_runs

    events = []
    manifest, corpus = _corpus_inputs(tmp_path)
    decision = _decision(
        run_id="moved",
        output_namespace="authorized-training",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    corpus.write_text('{"messages":["moved"]}\n', encoding="utf-8")
    _guard_spy(monkeypatch, events)
    prior_tinker = sys.modules.get("tinker")

    with pytest.raises(AdmissionDeniedError, match="input artifact.*moved"):
        tinker_runs.run_sft(
            manifest,
            run_name="moved",
            admission_controller=_controller(tmp_path),
            admission_decision=decision,
        )

    assert sys.modules.get("tinker") is prior_tinker
    assert events == ["guard"]


def test_run_sft_atomic_result_failure_preserves_prior_lineage_file(tmp_path, monkeypatch):
    from lab.experiments import tinker_runs
    from lab.qualification import store

    events = []
    monkeypatch.chdir(tmp_path)
    manifest, corpus = _corpus_inputs(tmp_path)
    decision = _decision(
        run_id="atomic",
        output_namespace="authorized-training",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    _install_fake_tinker(monkeypatch, events)
    _guard_spy(monkeypatch, events)
    monkeypatch.setattr(
        tinker_runs,
        "load_corpus_datums",
        lambda _path, **_kwargs: ([object()], {"model": "m", "n_datums": 1, "n_tokens": 1}),
    )
    destination = tmp_path / "authorized-training" / "sft_atomic.json"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"prior-authority\n")
    real_atomic_write = store.atomic_write

    def fail_result(path, payload):
        if Path(path).name == destination.name:
            raise OSError("injected result publication failure")
        return real_atomic_write(path, payload)

    monkeypatch.setattr(store, "atomic_write", fail_result)
    with pytest.raises(OSError, match="result publication failure"):
        tinker_runs.run_sft(
            manifest,
            epochs=1,
            batch_size=1,
            run_name="atomic",
            admission_controller=_controller(tmp_path),
            admission_decision=decision,
        )

    assert destination.read_bytes() == b"prior-authority\n"


@pytest.mark.parametrize("corpus_path", ["../outside.jsonl", "C:/outside.jsonl", "bad\\path"])
def test_run_sft_rejects_corpus_paths_outside_manifest_directory(
    tmp_path, monkeypatch, corpus_path
):
    from lab.experiments import tinker_runs

    manifest = tmp_path / "corpus_manifest.json"
    manifest.write_text(json.dumps({"corpus_path": corpus_path}) + "\n", encoding="utf-8")
    decision = _decision(
        run_id="unsafe",
        output_namespace="authorized-training",
        input_artifacts=(_artifact(manifest),),
    )
    events = []
    _guard_spy(monkeypatch, events)

    with pytest.raises(AdmissionDeniedError, match="corpus_path"):
        tinker_runs.run_sft(
            manifest,
            run_name="unsafe",
            admission_controller=_controller(tmp_path),
            admission_decision=decision,
        )

    assert events == ["guard"]


def test_epoch3_revalidates_before_every_training_and_save_operation(tmp_path, monkeypatch):
    from lab.experiments import r5sft_ep3_run

    events = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        r5sft_ep3_run,
        "EP2_PATH",
        "tinker://authority:train:0/weights/r5sft0-state-ep2",
    )
    manifest, corpus = _corpus_inputs(tmp_path)
    monkeypatch.setattr(r5sft_ep3_run, "MANIFESTS", (manifest,))
    remote_sha = "e" * 64
    lineage = tmp_path / "ep2-lineage.json"
    lineage.write_text(
        json.dumps(
            {
                "schema_version": "training-state-lineage/v1",
                "remote_state_uri": r5sft_ep3_run.EP2_PATH,
                "remote_state_sha256": remote_sha,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    remote_ref = ArtifactRef(uri=r5sft_ep3_run.EP2_PATH, sha256=remote_sha)
    decision = _decision(
        run_id="r5sft0-ep3",
        output_namespace="authorized-ep3",
        input_artifacts=(_artifact(manifest), _artifact(corpus), _artifact(lineage), remote_ref),
    )
    _install_fake_tinker(monkeypatch, events)
    _guard_spy(monkeypatch, events)
    monkeypatch.setattr(
        r5sft_ep3_run,
        "load_corpus_datums",
        lambda _paths, **_kwargs: ([object()], {"model": "m", "n_datums": 1, "n_tokens": 1}),
    )
    r5sft_ep3_run.main(
        admission_controller=_controller(tmp_path),
        admission_decision=decision,
        ep2_lineage_manifest=lineage,
    )

    _assert_every_external_call_is_immediately_guarded(events)
    result = json.loads(
        (tmp_path / "authorized-ep3" / "sft_r5sft0_ep3.json").read_text(encoding="utf-8")
    )
    assert result["remote_state_authority_sha256"] == remote_sha
    assert result["remote_state_byte_verified"] is False
    assert result["lineage_manifest_sha256"] == _artifact(lineage).sha256


def test_epoch3_without_local_remote_state_lineage_fails_before_sdk_import(tmp_path, monkeypatch):
    from lab.experiments import r5sft_ep3_run

    events = []
    monkeypatch.setattr(
        r5sft_ep3_run,
        "EP2_PATH",
        "tinker://authority:train:0/weights/r5sft0-state-ep2",
    )
    manifest, corpus = _corpus_inputs(tmp_path)
    monkeypatch.setattr(r5sft_ep3_run, "MANIFESTS", (manifest,))
    decision = _decision(
        run_id="r5sft0-ep3",
        output_namespace="authorized-ep3",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    _guard_spy(monkeypatch, events)
    prior_tinker = sys.modules.get("tinker")

    with pytest.raises(AdmissionDeniedError, match="local lineage manifest"):
        r5sft_ep3_run.main(
            admission_controller=_controller(tmp_path),
            admission_decision=decision,
        )

    assert sys.modules.get("tinker") is prior_tinker
    assert events == ["guard"]


def test_epoch3_rejects_legacy_sampler_weights_even_with_lineage(tmp_path, monkeypatch):
    from lab.experiments import r5sft_ep3_run

    events = []
    manifest, corpus = _corpus_inputs(tmp_path)
    monkeypatch.setattr(r5sft_ep3_run, "MANIFESTS", (manifest,))
    decision = _decision(
        run_id="r5sft0-ep3",
        output_namespace="authorized-ep3",
        input_artifacts=(_artifact(manifest), _artifact(corpus)),
    )
    _guard_spy(monkeypatch, events)
    prior_tinker = sys.modules.get("tinker")

    with pytest.raises(AdmissionDeniedError, match="sampler weights, not resumable"):
        r5sft_ep3_run.main(
            admission_controller=_controller(tmp_path),
            admission_decision=decision,
            ep2_lineage_manifest=tmp_path / "irrelevant.json",
        )

    assert sys.modules.get("tinker") is prior_tinker
    assert events == ["guard"]
