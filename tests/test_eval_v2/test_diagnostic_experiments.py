import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path

import httpx
import pytest

import lab.eval_v2.diagnostic_experiments as diagnostic_module
from lab.eval_v2.diagnostic_experiments import (
    abort_diagnostic_attempt,
    append_diagnostic_record,
    begin_diagnostic_attempt,
    begin_instrument_capture,
    end_instrument_capture,
    preflight_diagnostic_spec,
    reconcile_diagnostic_run,
)
from src.research_runtime.contracts import (
    CompletionProvenance,
    ContentFingerprint,
    ModelCallTrace,
    ProviderCallTrace,
    ResearchRequest,
    ResearchRunResult,
    RunMetrics,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TerminalPhase,
)

_RAW = b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}'


def _model_trace(content: str = "{}", *, overlap: bool = False) -> ModelCallTrace:
    return ModelCallTrace(
        sequence=1,
        request_message_shapes=(),
        parsed_content=ContentFingerprint.from_text(content),
        parsed_reasoning=ContentFingerprint.from_text(None),
        tool_call_count=0,
        finish_reason="stop",
        provider_model="local-qwen",
        input_tokens=10,
        output_tokens=2,
        latency_ms=5,
        overlapped_call=overlap,
    )


def _provider_trace(raw: bytes, content: str = "{}") -> ProviderCallTrace:
    return ProviderCallTrace(
        sequence=1,
        method="POST",
        url_path="/v1/chat/completions",
        request_body=ContentFingerprint.from_text("request"),
        request_message_shapes=(),
        request_model="local-qwen",
        response_received=True,
        status_code=200,
        response_body=ContentFingerprint.from_bytes(raw),
        response_json_valid=True,
        provider_content=ContentFingerprint.from_text(content),
        provider_reasoning=ContentFingerprint.from_text(None),
        tool_call_count=0,
        finish_reason="stop",
        response_model="local-qwen",
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
        latency_ms=4,
    )


def _runtime_config(*, context: int = 16384) -> RuntimeConfig:
    return RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="local-qwen",
        provider="local_openai_compatible",
        endpoint="http://127.0.0.1:11434/v1",
        model_digest="a" * 64,
        tool_names=(),
        system_prompt="Use evidence.",
        decoding={"temperature": 0.0, "top_p": 1.0, "top_k": None, "seed": 42},
        context_window_tokens=context,
    )


def _runtime_result_bytes(
    model_trace: ModelCallTrace,
    provider_trace: ProviderCallTrace,
    *,
    context: int = 16384,
) -> bytes:
    result = ResearchRunResult(
        status=RunStatus.COMPLETED,
        config=_runtime_config(context=context),
        request=ResearchRequest(prompt="Research", thread_id="diagnostic"),
        final_text="{}",
        metrics=RunMetrics(model_calls=1, input_tokens=10, output_tokens=2, total_tokens=12),
        invocation_started=True,
        terminal_phase=TerminalPhase.COMPLETED,
        raw_final_assistant_content="{}",
        completion_provenance=CompletionProvenance.ASSISTANT_MESSAGE,
        accounting_available=True,
        model_call_traces=(model_trace,),
        provider_call_traces=(provider_trace,),
    )
    return (result.model_dump_json(indent=2) + "\n").encode()


def _write_test_spec(tmp_path: Path, *, warmup_per_arm: int = 0) -> dict[str, str]:
    spec = {
        "schema_version": "bill-case-brief-diagnostic-spec/v1",
        "experiment_id": "capacity-v1",
        "diagnostic_root": "lab/eval_v2/diagnostic_runs",
        "cases": [{"case_id": "case-1"}, {"case_id": "case-2"}],
        "arms": [
            {"arm_id": "ctx-16k", "runtime_fingerprint": _runtime_config().fingerprint},
            {
                "arm_id": "ctx-24k",
                "runtime_fingerprint": _runtime_config(context=24576).fingerprint,
            },
        ],
        "schedule": {
            "algorithm": "balanced_latin_square",
            "case_order": ["case-1", "case-2"],
            "arm_order": ["ctx-16k", "ctx-24k"],
            "repetitions": 1,
            "warmup": {"per_arm": warmup_per_arm, "excluded_from_analysis": True},
        },
    }
    raw = (json.dumps(spec, indent=2, sort_keys=True) + "\n").encode()
    path = tmp_path / "lab/eval_v2/specs/diagnostics/test.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    return {
        "path": path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _append_next(
    tmp_path: Path,
    spec_reference: dict[str, str],
    *,
    overlap: bool = False,
) -> dict[str, object]:
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    model_trace = _model_trace(overlap=overlap)
    provider_trace = _provider_trace(_RAW)
    context = 16384 if attempt["arm_id"] == "ctx-16k" else 24576
    return append_diagnostic_record(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
        case_id=attempt["case_id"],
        arm_id=attempt["arm_id"],
        repetition=attempt["repetition"],
        attempt_reference=attempt["reference"],
        model_traces=(model_trace,),
        provider_traces=(provider_trace,),
        raw_provider_bodies={1: _RAW},
        runtime_result_bytes=_runtime_result_bytes(
            model_trace,
            provider_trace,
            context=context,
        ),
        instrument_artifacts=_instrument_artifacts(attempt["reference"]),
        parser_error=None,
        derived={"schema_valid": True},
    )


def _instrument_artifacts(attempt_reference: dict[str, str]) -> dict[str, bytes]:
    stderr_range = b"offloaded 100/100 layers to GPU\n"
    return {
        "capture_binding.json": json.dumps(
            {"attempt": attempt_reference, "started_ns": 1, "ended_ns": 2}
        ).encode(),
        "gpu_after.csv": b"RTX 5080, 1000, 12000\n",
        "gpu_before.csv": b"RTX 5080, 0, 1000\n",
        "instrumentation_probe.json": b'{"valid":true}',
        "provider_process_after.json": b'{"models":["local-qwen"]}',
        "provider_process_before.json": b'{"models":["local-qwen"]}',
        "provider_identity.txt": b"ollama version is 0.32.15\n",
        "provider_startup_attestation.log": b"synthetic startup\n",
        "provider_stderr_range.json": json.dumps(
            {
                "start_offset": 0,
                "end_offset": len(stderr_range),
                "range_sha256": hashlib.sha256(stderr_range).hexdigest(),
            }
        ).encode(),
        "provider_stderr_range.log": stderr_range,
    }


def test_diagnostic_ledger_pins_untrusted_blobs_and_chains_records(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    first = _append_next(tmp_path, spec_reference)
    second = _append_next(tmp_path, spec_reference)

    state = reconcile_diagnostic_run(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )

    assert first["sequence"] == 1
    assert second["sequence"] == 2
    assert state == {
        "experiment_id": "capacity-v1",
        "record_count": 2,
        "coordinates": ["case-1|ctx-16k|1", "case-1|ctx-24k|1"],
        "complete": False,
        "next_coordinate": "case-2|ctx-24k|1",
        "stopped": False,
        "stop_reason": None,
    }
    second_journal = json.loads(Path(second["journal_path"]).read_text(encoding="utf-8"))
    assert second_journal["predecessor"]["sha256"] == first["journal_sha256"]
    record = json.loads(Path(first["record_path"]).read_text(encoding="utf-8"))
    assert record["untrusted_artifacts"]["provider_responses"][0]["sha256"]
    assert record["untrusted_artifacts"]["runtime_result"]["sha256"]


def test_diagnostic_ledger_rejects_a_second_unresolved_attempt(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )

    with pytest.raises(ValueError, match="unresolved attempt"):
        begin_diagnostic_attempt(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
        )


def test_expected_coordinate_is_checked_inside_atomic_claim(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)

    with pytest.raises(ValueError, match="schedule advanced"):
        begin_diagnostic_attempt(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
            expected_coordinate="case-2|ctx-24k|1",
        )

    state = reconcile_diagnostic_run(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    assert state["record_count"] == 0
    assert state["stopped"] is False


def test_journal_write_failure_can_be_durably_aborted_with_orphan_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    spec_reference = _write_test_spec(tmp_path)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    model_trace = _model_trace()
    provider_trace = _provider_trace(_RAW)
    original_write = diagnostic_module._write_exclusive

    def fail_journal(path: Path, raw: bytes, *, label: str) -> None:
        if label == "diagnostic journal entry":
            raise OSError("simulated journal write failure")
        original_write(path, raw, label=label)

    monkeypatch.setattr(diagnostic_module, "_write_exclusive", fail_journal)
    with pytest.raises(OSError, match="journal write failure"):
        append_diagnostic_record(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
            case_id=attempt["case_id"],
            arm_id=attempt["arm_id"],
            repetition=attempt["repetition"],
            attempt_reference=attempt["reference"],
            model_traces=(model_trace,),
            provider_traces=(provider_trace,),
            raw_provider_bodies={1: _RAW},
            runtime_result_bytes=_runtime_result_bytes(model_trace, provider_trace),
            instrument_artifacts=_instrument_artifacts(attempt["reference"]),
            parser_error=None,
            derived={"schema_valid": True},
        )

    monkeypatch.setattr(diagnostic_module, "_write_exclusive", original_write)
    abort = abort_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
        attempt_reference=attempt["reference"],
        stage="record_append",
        error="OSError: simulated journal write failure",
    )
    assert len(abort["orphan_records"]) == 1

    state = reconcile_diagnostic_run(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    assert state["record_count"] == 0
    assert state["stopped"] is True
    assert state["stop_reason"] == "record_append: OSError: simulated journal write failure"


def test_insufficient_trace_is_journaled_as_apparatus_stop_and_blocks_continuation(
    tmp_path: Path,
) -> None:
    spec_reference = _write_test_spec(tmp_path)
    first = _append_next(tmp_path, spec_reference, overlap=True)

    assert first["stopped"] is True
    state = reconcile_diagnostic_run(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    assert state["stopped"] is True
    assert "ordinal correlation is ambiguous" in state["stop_reason"]

    with pytest.raises(ValueError, match="stopped after an apparatus record"):
        begin_diagnostic_attempt(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
        )


def test_reconciliation_detects_untrusted_blob_tampering(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    written = _append_next(tmp_path, spec_reference)
    record = json.loads(Path(written["record_path"]).read_text(encoding="utf-8"))
    blob_path = tmp_path / record["untrusted_artifacts"]["provider_responses"][0]["path"]
    blob_path.write_bytes(blob_path.read_bytes() + b"tampered")

    with pytest.raises(ValueError, match="artifact digest mismatch"):
        reconcile_diagnostic_run(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
        )


def test_diagnostic_record_rejects_missing_environment_instruments(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    model_trace = _model_trace()
    provider_trace = _provider_trace(_RAW)

    with pytest.raises(ValueError, match="instrument artifact contract is incomplete"):
        append_diagnostic_record(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
            case_id="case-1",
            arm_id="ctx-16k",
            repetition=1,
            attempt_reference=attempt["reference"],
            model_traces=(model_trace,),
            provider_traces=(provider_trace,),
            raw_provider_bodies={1: _RAW},
            runtime_result_bytes=_runtime_result_bytes(model_trace, provider_trace),
            instrument_artifacts={},
            parser_error=None,
        )


def test_unresolved_attempt_is_a_fail_closed_stop(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )

    state = reconcile_diagnostic_run(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )

    assert state["stopped"] is True
    assert state["next_coordinate"] is None
    assert attempt["coordinate"] in state["stop_reason"]


def test_instrument_failure_can_durably_abort_an_attempt(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    abort_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
        attempt_reference=attempt["reference"],
        stage="gpu_after",
        error="nvidia-smi timed out",
        partial_artifacts={"gpu_before.csv": b"captured\n"},
    )

    state = reconcile_diagnostic_run(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )

    assert state["stopped"] is True
    assert state["stop_reason"] == "gpu_after: nvidia-smi timed out"


def test_diagnostic_record_rejects_trace_copy_divergence(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    embedded_model = _model_trace()
    supplied_model = _model_trace(overlap=True)
    provider_trace = _provider_trace(_RAW)

    with pytest.raises(ValueError, match="model-call trace differs"):
        append_diagnostic_record(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
            case_id=attempt["case_id"],
            arm_id=attempt["arm_id"],
            repetition=attempt["repetition"],
            attempt_reference=attempt["reference"],
            model_traces=(supplied_model,),
            provider_traces=(provider_trace,),
            raw_provider_bodies={1: _RAW},
            runtime_result_bytes=_runtime_result_bytes(embedded_model, provider_trace),
            instrument_artifacts=_instrument_artifacts(attempt["reference"]),
            parser_error=None,
        )


def test_diagnostic_record_rejects_runtime_identity_from_another_arm(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    model_trace = _model_trace()
    provider_trace = _provider_trace(_RAW)

    with pytest.raises(ValueError, match="runtime identity"):
        append_diagnostic_record(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
            case_id=attempt["case_id"],
            arm_id=attempt["arm_id"],
            repetition=attempt["repetition"],
            attempt_reference=attempt["reference"],
            model_traces=(model_trace,),
            provider_traces=(provider_trace,),
            raw_provider_bodies={1: _RAW},
            runtime_result_bytes=_runtime_result_bytes(
                model_trace,
                provider_trace,
                context=24576,
            ),
            instrument_artifacts=_instrument_artifacts(attempt["reference"]),
            parser_error=None,
        )


def test_reconciliation_rejects_orphaned_record(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    first = _append_next(tmp_path, spec_reference)
    orphan = Path(first["record_path"]).parent / "orphan.json"
    orphan.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="without a matching journal"):
        reconcile_diagnostic_run(
            tmp_path,
            experiment_id="capacity-v1",
            spec_reference=spec_reference,
        )


@pytest.mark.asyncio
async def test_instrument_command_timeout_kills_and_reaps_process(monkeypatch) -> None:
    class HungProcess:
        returncode = None
        killed = False

        async def communicate(self):
            await asyncio.Event().wait()

        def kill(self):
            self.killed = True

        async def wait(self):
            return -9

    process = HungProcess()

    async def create_process(*args, **kwargs):
        del args, kwargs
        return process

    monkeypatch.setattr(diagnostic_module.asyncio, "create_subprocess_exec", create_process)

    with pytest.raises(TimeoutError, match="instrument command timed out"):
        await diagnostic_module._command_bytes("hung-instrument", timeout_seconds=0.001)

    assert process.killed is True


@pytest.mark.asyncio
async def test_instrument_capture_binds_process_gpu_identity_probe_and_log_range(
    tmp_path: Path,
) -> None:
    stderr_path = tmp_path / "ollama-stderr.log"
    stderr_path.write_bytes(b"startup\n")
    snapshots = iter((b"gpu-before\n", b"gpu-after\n"))

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/ps"
        return httpx.Response(200, json={"models": [{"name": "local-qwen"}]}, request=request)

    async def gpu_snapshotter() -> bytes:
        return next(snapshots)

    async def provider_identity() -> bytes:
        return b"ollama version is 0.32.15\n"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        started = await begin_instrument_capture(
            "http://127.0.0.1:11434/v1",
            stderr_path,
            {"path": "attempt.json", "sha256": "a" * 64},
            b'{"verified":true}',
            http_async_client=client,
            gpu_snapshotter=gpu_snapshotter,
            provider_identity_reader=provider_identity,
        )
        with stderr_path.open("ab") as stream:
            stream.write(b"case-specific log\n")
        artifacts = await end_instrument_capture(
            started,
            http_async_client=client,
            gpu_snapshotter=gpu_snapshotter,
        )

    assert artifacts["gpu_before.csv"] == b"gpu-before\n"
    assert artifacts["gpu_after.csv"] == b"gpu-after\n"
    assert artifacts["provider_identity.txt"] == b"ollama version is 0.32.15\n"
    assert artifacts["provider_ownership_before.json"] == b'{"verified":true}'
    assert artifacts["provider_stderr_range.log"] == b"case-specific log\n"
    stderr_metadata = json.loads(artifacts["provider_stderr_range.json"])
    assert stderr_metadata["end_offset"] > stderr_metadata["start_offset"]
    assert json.loads(artifacts["provider_process_before.json"])["models"]
    assert json.loads(artifacts["provider_process_after.json"])["models"]
    assert json.loads(artifacts["instrumentation_probe.json"])["valid"] is True


@pytest.mark.asyncio
async def test_instrument_capture_rejects_same_inode_copytruncate(tmp_path: Path) -> None:
    stderr_path = tmp_path / "ollama-stderr.log"
    stderr_path.write_bytes(b"stable-prefix\n")

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": []}, request=request)

    async def gpu_snapshotter() -> bytes:
        return b"gpu\n"

    async def provider_identity() -> bytes:
        return b"ollama version is 0.32.15\n"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        started = await begin_instrument_capture(
            "http://127.0.0.1:11434/v1",
            stderr_path,
            {"path": "attempt.json", "sha256": "a" * 64},
            b'{"verified":true}',
            http_async_client=client,
            gpu_snapshotter=gpu_snapshotter,
            provider_identity_reader=provider_identity,
        )
        stderr_path.write_bytes(b"replacement-log-that-is-longer\n")
        with pytest.raises(ValueError, match="prefix changed"):
            await end_instrument_capture(
                started,
                http_async_client=client,
                gpu_snapshotter=gpu_snapshotter,
            )


def test_capacity_preregistration_is_admissible_and_expands_balanced_schedule() -> None:
    repo_root = Path(__file__).resolve().parents[2]

    prepared = preflight_diagnostic_spec(
        repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v1.json",
        repo_root=repo_root,
    )

    assert prepared["admissible"] is True
    assert prepared["official_outcomes_verified"] == 8
    assert len(prepared["expanded_schedule"]) == 16
    assert len(prepared["warmup_schedule"]) == 2
    assert prepared["expanded_schedule"][:4] == [
        {
            "sequence": 1,
            "case_id": "bcb_case_b36e5aa71ec0a7cae3413830",
            "arm_id": "ctx16k",
            "repetition": 1,
        },
        {
            "sequence": 2,
            "case_id": "bcb_case_b36e5aa71ec0a7cae3413830",
            "arm_id": "ctx24k",
            "repetition": 1,
        },
        {
            "sequence": 3,
            "case_id": "bcb_case_5666bba16913a8e1a8467745",
            "arm_id": "ctx24k",
            "repetition": 1,
        },
        {
            "sequence": 4,
            "case_id": "bcb_case_5666bba16913a8e1a8467745",
            "arm_id": "ctx16k",
            "repetition": 1,
        },
    ]
    assert all(prepared["spec"]["instruments"].values())


def test_three_arm_schedule_balances_directed_carryover_and_materializes_warmups() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    prepared = preflight_diagnostic_spec(
        repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_response_transport_v1.json",
        repo_root=repo_root,
    )
    rows = [
        prepared["expanded_schedule"][index : index + 3]
        for index in range(0, len(prepared["expanded_schedule"]), 3)
    ]
    carryover = Counter(
        (row[index]["arm_id"], row[index + 1]["arm_id"]) for row in rows for index in range(2)
    )

    assert len(prepared["warmup_schedule"]) == 3
    assert all(item["excluded_from_analysis"] for item in prepared["warmup_schedule"])
    assert set(carryover.values()) == {4}
    assert len(carryover) == 6
    assert prepared["spec"]["dependency"]["experiment_id"] == "capacity-cliff-v4"
    assert prepared["spec"]["runtime_pins"]["endpoint"] == "http://127.0.0.1:11435/v1"


def test_scope_preregistration_stays_blocked_until_transport_winner_is_pinned() -> None:
    repo_root = Path(__file__).resolve().parents[2]

    prepared = preflight_diagnostic_spec(
        repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_scope_contract_v1.json",
        repo_root=repo_root,
    )

    assert prepared["admissible"] is False
    assert prepared["blocked_reason"] == "response-transport-v1 winner is not pinned"


def test_context_recipe_contract_accepts_matching_pin_and_rejects_drift(
    tmp_path: Path,
) -> None:
    recipe_raw = b"FROM ./model.gguf\nPARAMETER num_ctx 24576\n"
    recipe_path = tmp_path / "lab/eval_v2/specs/model-24k.Modelfile"
    recipe_path.parent.mkdir(parents=True)
    recipe_path.write_bytes(recipe_raw)
    arm = {
        "arm_id": "ctx24k",
        "requested_context_tokens": 24576,
        "model_recipe": {
            "path": recipe_path.relative_to(tmp_path).as_posix(),
            "sha256": hashlib.sha256(recipe_raw).hexdigest(),
        },
    }

    diagnostic_module._verify_context_recipe(tmp_path, arm)

    with pytest.raises(ValueError, match="declares num_ctx 32768 but recipe pins 24576"):
        diagnostic_module._verify_context_recipe(
            tmp_path,
            {**arm, "requested_context_tokens": 32768},
        )


def test_protocol_correction_requires_only_excluded_predecessor_records(
    tmp_path: Path,
) -> None:
    excluded_root = tmp_path / "excluded"
    excluded_spec = _write_test_spec(excluded_root, warmup_per_arm=1)
    excluded_record = _append_next(excluded_root, excluded_spec)
    correction = {
        "experiment_id": "capacity-v1",
        "reason": "The declared treatment did not match the provider model context.",
        "spec": excluded_spec,
        "journal_head": {
            "path": Path(excluded_record["journal_path"]).relative_to(excluded_root).as_posix(),
            "sha256": excluded_record["journal_sha256"],
        },
    }

    diagnostic_module._verify_protocol_correction_provenance(excluded_root, correction)

    analyzed_root = tmp_path / "analyzed"
    analyzed_spec = _write_test_spec(analyzed_root)
    analyzed_record = _append_next(analyzed_root, analyzed_spec)
    correction["spec"] = analyzed_spec
    correction["journal_head"] = {
        "path": Path(analyzed_record["journal_path"]).relative_to(analyzed_root).as_posix(),
        "sha256": analyzed_record["journal_sha256"],
    }
    with pytest.raises(ValueError, match="contains an analyzed record"):
        diagnostic_module._verify_protocol_correction_provenance(analyzed_root, correction)


def test_restart_can_bind_a_durable_abort_before_any_analyzed_record(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path, warmup_per_arm=1)
    _append_next(tmp_path, spec_reference)
    journal_head = _append_next(tmp_path, spec_reference)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    abort = abort_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
        attempt_reference=attempt["reference"],
        stage="provider_identity_race",
        error="dedicated provider did not own the endpoint",
    )
    restart = {
        "experiment_id": "capacity-v1",
        "reason": "The provider identity race occurred before any analyzed coordinate.",
        "stopped_abort": abort["reference"],
        "journal_head": {
            "path": Path(journal_head["journal_path"]).relative_to(tmp_path).as_posix(),
            "sha256": journal_head["journal_sha256"],
        },
    }

    diagnostic_module._verify_restart_provenance(tmp_path, restart)

    restart["stopped_record"] = {"path": "record.json", "sha256": "0" * 64}
    with pytest.raises(ValueError, match="restart provenance is invalid"):
        diagnostic_module._verify_restart_provenance(tmp_path, restart)


def test_abort_restart_rejects_a_predecessor_with_an_analyzed_record(tmp_path: Path) -> None:
    spec_reference = _write_test_spec(tmp_path)
    journal_head = _append_next(tmp_path, spec_reference)
    attempt = begin_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
    )
    abort = abort_diagnostic_attempt(
        tmp_path,
        experiment_id="capacity-v1",
        spec_reference=spec_reference,
        attempt_reference=attempt["reference"],
        stage="provider_ownership_recheck",
        error="dedicated provider ownership changed across the durable claim",
    )
    restart = {
        "experiment_id": "capacity-v1",
        "reason": "The provider changed after an analyzed coordinate.",
        "stopped_abort": abort["reference"],
        "journal_head": {
            "path": Path(journal_head["journal_path"]).relative_to(tmp_path).as_posix(),
            "sha256": journal_head["journal_sha256"],
        },
    }

    with pytest.raises(ValueError, match="contains an analyzed record"):
        diagnostic_module._verify_restart_provenance(tmp_path, restart)


def test_preregistration_rejects_restart_and_protocol_correction_together(
    tmp_path: Path,
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    source = json.loads(
        (
            repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v1.json"
        ).read_text(encoding="utf-8")
    )
    source["restart_of"] = {}
    source["protocol_correction_of"] = {}
    spec_path = tmp_path / "mixed-provenance.json"
    spec_path.write_text(json.dumps(source), encoding="utf-8")

    with pytest.raises(
        ValueError,
        match="^diagnostic spec cannot be both a restart and a protocol correction$",
    ):
        preflight_diagnostic_spec(spec_path, repo_root=repo_root)


def _isolated_ctx16k_build_attestation(tmp_path: Path) -> tuple[dict[str, object], dict]:
    repo_root = Path(__file__).resolve().parents[2]
    spec = json.loads(
        (
            repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v3.json"
        ).read_text(encoding="utf-8")
    )
    arm = dict(spec["arms"][0])
    recipe_raw = (repo_root / arm["model_recipe"]["path"]).read_bytes()
    recipe_path = tmp_path / "ctx16k.Modelfile"
    recipe_path.write_bytes(recipe_raw)
    recipe_reference = {
        "path": recipe_path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(recipe_raw).hexdigest(),
    }
    attestation = json.loads(
        (repo_root / arm["build_attestation"]["path"]).read_text(encoding="utf-8")
    )
    attestation["recipe"] = recipe_reference
    attestation_raw = (json.dumps(attestation, indent=2) + "\n").encode()
    attestation_path = tmp_path / "ctx16k.build-attestation.json"
    attestation_path.write_bytes(attestation_raw)
    arm["model_recipe"] = recipe_reference
    arm["build_attestation"] = {
        "path": attestation_path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(attestation_raw).hexdigest(),
    }
    return arm, attestation


def test_ollama_build_attestation_rejects_parameter_layer_byte_drift(tmp_path: Path) -> None:
    arm, attestation = _isolated_ctx16k_build_attestation(tmp_path)
    attestation["parameter_layer"]["bytes"] = "eyJudW1fY3R4IjoyNDU3Nn0K"
    attestation_path = tmp_path / "ctx16k.build-attestation.json"
    attestation_raw = (json.dumps(attestation, indent=2) + "\n").encode()
    attestation_path.write_bytes(attestation_raw)
    arm["build_attestation"]["sha256"] = hashlib.sha256(attestation_raw).hexdigest()

    with pytest.raises(ValueError, match="parameter layer bytes do not match the pinned digest"):
        diagnostic_module._verify_ollama_build_attestation(tmp_path, arm)


def test_ollama_build_attestation_rejects_raw_source_model_layer_mismatch(
    tmp_path: Path,
) -> None:
    arm, attestation = _isolated_ctx16k_build_attestation(tmp_path)
    attestation["source"]["sha256"] = "0" * 64
    attestation_path = tmp_path / "ctx16k.build-attestation.json"
    attestation_raw = (json.dumps(attestation, indent=2) + "\n").encode()
    attestation_path.write_bytes(attestation_raw)
    arm["build_attestation"]["sha256"] = hashlib.sha256(attestation_raw).hexdigest()

    with pytest.raises(ValueError, match="raw GGUF source differs from the model layer"):
        diagnostic_module._verify_ollama_build_attestation(tmp_path, arm)


def test_capacity_v3_preregistration_pins_ollama_build_attestations() -> None:
    repo_root = Path(__file__).resolve().parents[2]

    prepared = preflight_diagnostic_spec(
        repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v3.json",
        repo_root=repo_root,
    )

    assert prepared["admissible"] is True
    assert prepared["spec"]["context_recipe_contract"] == "pinned_ollama_build_attestation/v1"
    assert [arm["requested_context_tokens"] for arm in prepared["spec"]["arms"]] == [
        16384,
        24576,
    ]
    assert all("build_attestation" in arm for arm in prepared["spec"]["arms"])


def test_capacity_v4_preregistration_binds_abort_and_isolates_provider_port() -> None:
    repo_root = Path(__file__).resolve().parents[2]

    prepared = preflight_diagnostic_spec(
        repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v4.json",
        repo_root=repo_root,
    )

    assert prepared["admissible"] is True
    assert prepared["spec"]["runtime_pins"]["endpoint"] == "http://127.0.0.1:11435/v1"
    assert (
        prepared["spec"]["runtime_pins"]["runtime_identity_contract"]
        == "complete_runtime_config/v1"
    )
    assert prepared["spec"]["runtime_pins"]["ollama"]["max_loaded_models"] == 1
    assert prepared["spec"]["restart_of"]["stopped_abort"]["sha256"] == (
        "1ca479b36f8caaf63ee6d5d7b50d16f3f08371a7095d7dfdae28bdc6f3e3df23"
    )
    assert len(prepared["execution_schedule"]) == 18
    assert (
        sum(item.get("excluded_from_analysis") is True for item in prepared["execution_schedule"])
        == 2
    )


def test_complete_runtime_pins_are_applied_to_the_executable_config() -> None:
    from lab.eval_v2.successor_case_brief import preflight_run_spec

    repo_root = Path(__file__).resolve().parents[2]
    spec = json.loads(
        (
            repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v4.json"
        ).read_text(encoding="utf-8")
    )
    official = preflight_run_spec(
        repo_root / spec["official_run_spec"]["path"],
        repo_root=repo_root,
        require_all_sealed=False,
    )

    config = diagnostic_module._diagnostic_runtime_config(
        official.runtime_config,
        spec["arms"][0],
        spec["runtime_pins"],
    )

    assert config.provider_implementation == "ollama 0.32.15"
    assert config.endpoint == "http://127.0.0.1:11435/v1"
    assert config.decoding is not None and config.decoding.seed == 42
    assert config.max_model_calls == 6
    assert config.max_total_tokens == 32768
    assert config.timeout_seconds == 900.0
    assert config.fingerprint == spec["arms"][0]["runtime_fingerprint"]


def test_capacity_v4_preregistration_rejects_runtime_pin_drift(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    source = json.loads(
        (
            repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v4.json"
        ).read_text(encoding="utf-8")
    )
    source["runtime_pins"]["decoding"]["seed"] = 43
    spec_path = tmp_path / "runtime-drift.json"
    spec_path.write_text(json.dumps(source), encoding="utf-8")

    with pytest.raises(ValueError, match="changes the frozen scientific protocol"):
        preflight_diagnostic_spec(spec_path, repo_root=repo_root)


def test_capacity_v4_restart_rejects_scientific_protocol_drift(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    source = json.loads(
        (
            repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v4.json"
        ).read_text(encoding="utf-8")
    )
    source["hypothesis"] = "A scientifically different hypothesis."
    spec_path = tmp_path / "scientific-drift.json"
    spec_path.write_text(json.dumps(source), encoding="utf-8")

    with pytest.raises(ValueError, match="changes the frozen scientific protocol"):
        preflight_diagnostic_spec(spec_path, repo_root=repo_root)


def test_preregistration_rejects_a_case_without_official_exposure(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    source = json.loads(
        (
            repo_root / "lab/eval_v2/specs/diagnostics/bill_case_brief_capacity_cliff_v1.json"
        ).read_text(encoding="utf-8")
    )
    source["cases"][0]["case_id"] = "not-exposed"
    spec_path = tmp_path / "invalid.json"
    spec_path.write_text(json.dumps(source), encoding="utf-8")

    with pytest.raises(ValueError, match="not an officially exposed outcome"):
        preflight_diagnostic_spec(spec_path, repo_root=repo_root)
