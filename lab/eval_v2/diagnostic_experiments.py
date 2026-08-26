"""Append-only, non-scientific ledger for replays of already exposed cases."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import os
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import time_ns
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx

from lab.eval_v2.bill_case_brief import sha256_bytes
from src.research_runtime.contracts import (
    ModelCallTrace,
    ProviderCallTrace,
    ResearchRunResult,
    RunStatus,
    RuntimeConfig,
)
from src.research_runtime.provider_trace import (
    DiagnosticFailureMode,
    classify_diagnostic_failure,
    probe_openai_compatible_trace_path,
)

DIAGNOSTIC_RECORD_SCHEMA = "bill-case-brief-diagnostic-record/v1"
DIAGNOSTIC_JOURNAL_SCHEMA = "bill-case-brief-diagnostic-journal/v1"
DIAGNOSTIC_ATTEMPT_SCHEMA = "bill-case-brief-diagnostic-attempt/v1"
DIAGNOSTIC_ABORT_SCHEMA = "bill-case-brief-diagnostic-abort/v1"
DIAGNOSTIC_SPEC_SCHEMA = "bill-case-brief-diagnostic-spec/v1"
_SAFE_EXPERIMENT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
_REQUIRED_INSTRUMENTS = {
    "raw_provider_response",
    "parsed_adapter_message",
    "per_call_token_usage",
    "finish_reason",
    "reasoning_fingerprint",
    "request_message_shapes",
    "parser_outcome",
    "tool_trace",
    "provider_process_snapshot",
    "provider_stderr_byte_range",
    "gpu_snapshot",
    "runtime_identity",
}
_REQUIRED_INSTRUMENT_ARTIFACTS = {
    "gpu_after.csv",
    "gpu_before.csv",
    "capture_binding.json",
    "instrumentation_probe.json",
    "provider_process_after.json",
    "provider_process_before.json",
    "provider_identity.txt",
    "provider_startup_attestation.log",
    "provider_stderr_range.json",
    "provider_stderr_range.log",
}
_OWNERSHIP_INSTRUMENT_ARTIFACT = "provider_ownership_before.json"

ByteReader = Callable[[], Awaitable[bytes]]
_INSTRUMENT_COMMAND_TIMEOUT_SECONDS = 30.0


def _required_instrument_artifacts(spec: Mapping[str, Any]) -> set[str]:
    required = set(_REQUIRED_INSTRUMENT_ARTIFACTS)
    runtime_pins = spec.get("runtime_pins")
    if isinstance(runtime_pins, dict) and (
        runtime_pins.get("runtime_identity_contract") == "complete_runtime_config/v1"
    ):
        required.add(_OWNERSHIP_INSTRUMENT_ARTIFACT)
    return required


@dataclass(frozen=True)
class InstrumentCaptureStart:
    attempt_reference: dict[str, str]
    started_ns: int
    endpoint: str
    stderr_path: Path
    stderr_offset: int
    stderr_device: int
    stderr_inode: int
    stderr_prefix_sha256: str
    stderr_startup_attestation: bytes
    provider_process_before: bytes
    gpu_before: bytes
    provider_identity: bytes
    provider_ownership_before: bytes
    instrumentation_probe: bytes


async def _command_bytes(
    *command: str,
    timeout_seconds: float = _INSTRUMENT_COMMAND_TIMEOUT_SECONDS,
) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_seconds)
    except TimeoutError as exc:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=5.0)
        except TimeoutError:
            pass
        raise TimeoutError(f"instrument command timed out: {' '.join(command)}") from exc
    if process.returncode != 0:
        raise RuntimeError(f"instrument command failed ({process.returncode}): {' '.join(command)}")
    return stdout


async def _default_gpu_snapshot() -> bytes:
    return await _command_bytes(
        "nvidia-smi",
        "--query-gpu=timestamp,name,driver_version,pstate,temperature.gpu,power.draw,"
        "utilization.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    )


async def _default_provider_identity() -> bytes:
    return await _command_bytes("ollama", "--version")


def _provider_api_url(endpoint: str, path: str, *, exact_loopback: bool = False) -> str:
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("provider endpoint must be an HTTP URL")
    if exact_loopback and (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.port is None
        or parsed.netloc != f"127.0.0.1:{parsed.port}"
        or parsed.path.rstrip("/") != "/v1"
    ):
        raise ValueError("diagnostic provider endpoint must be an exact loopback HTTP /v1 URL")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


async def _provider_process_snapshot(
    endpoint: str,
    http_async_client: httpx.AsyncClient | None,
) -> bytes:
    if http_async_client is None:
        async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
            response = await client.get(_provider_api_url(endpoint, "/api/ps", exact_loopback=True))
    else:
        response = await http_async_client.get(
            _provider_api_url(endpoint, "/api/ps", exact_loopback=True)
        )
    response.raise_for_status()
    raw = response.content
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("provider process snapshot is not JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise ValueError("provider process snapshot has no model inventory")
    return raw


async def begin_instrument_capture(
    endpoint: str,
    stderr_path: Path,
    attempt_reference: Mapping[str, str],
    provider_ownership_before: bytes,
    *,
    http_async_client: httpx.AsyncClient | None = None,
    gpu_snapshotter: ByteReader | None = None,
    provider_identity_reader: ByteReader | None = None,
) -> InstrumentCaptureStart:
    """Arm every external instrument before a diagnostic case is invoked."""

    if set(attempt_reference) != {"path", "sha256"}:
        raise ValueError("instrument capture requires a pinned diagnostic attempt")
    try:
        ownership = json.loads(provider_ownership_before)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("provider ownership attestation is not valid JSON") from exc
    if not isinstance(ownership, dict) or ownership.get("verified") is not True:
        raise ValueError("provider ownership attestation did not pass")
    path = stderr_path.resolve()
    stat = path.stat()
    gpu_reader = gpu_snapshotter or _default_gpu_snapshot
    identity_reader = provider_identity_reader or _default_provider_identity
    process_before, gpu_before, provider_identity, probe = await asyncio.gather(
        _provider_process_snapshot(endpoint, http_async_client),
        gpu_reader(),
        identity_reader(),
        probe_openai_compatible_trace_path(),
    )
    if not gpu_before or not provider_identity or probe.get("valid") is not True:
        raise ValueError("diagnostic instrumentation preflight did not pass")
    return InstrumentCaptureStart(
        attempt_reference=dict(attempt_reference),
        started_ns=time_ns(),
        endpoint=endpoint,
        stderr_path=path,
        stderr_offset=stat.st_size,
        stderr_device=stat.st_dev,
        stderr_inode=stat.st_ino,
        stderr_prefix_sha256=_sha256_file_prefix(path, stat.st_size),
        stderr_startup_attestation=_read_file_prefix(path, min(stat.st_size, 1024 * 1024)),
        provider_process_before=process_before,
        gpu_before=gpu_before,
        provider_identity=provider_identity,
        provider_ownership_before=provider_ownership_before,
        instrumentation_probe=_json_bytes(probe),
    )


async def end_instrument_capture(
    started: InstrumentCaptureStart,
    *,
    http_async_client: httpx.AsyncClient | None = None,
    gpu_snapshotter: ByteReader | None = None,
) -> dict[str, bytes]:
    """Close an armed case capture and return the exact required artifact set."""

    stderr_range, stderr_end_offset = _read_stderr_range(started)
    gpu_reader = gpu_snapshotter or _default_gpu_snapshot
    process_after, gpu_after = await asyncio.gather(
        _provider_process_snapshot(started.endpoint, http_async_client),
        gpu_reader(),
    )
    return {
        "capture_binding.json": _json_bytes(
            {
                "attempt": started.attempt_reference,
                "started_ns": started.started_ns,
                "ended_ns": time_ns(),
            }
        ),
        "gpu_after.csv": gpu_after,
        "gpu_before.csv": started.gpu_before,
        "instrumentation_probe.json": started.instrumentation_probe,
        "provider_identity.txt": started.provider_identity,
        "provider_ownership_before.json": started.provider_ownership_before,
        "provider_process_after.json": process_after,
        "provider_process_before.json": started.provider_process_before,
        "provider_startup_attestation.log": started.stderr_startup_attestation,
        "provider_stderr_range.json": _json_bytes(
            {
                "path": str(started.stderr_path),
                "device": started.stderr_device,
                "inode": started.stderr_inode,
                "start_offset": started.stderr_offset,
                "end_offset": stderr_end_offset,
                "prefix_sha256": started.stderr_prefix_sha256,
                "range_sha256": _sha256(stderr_range),
            }
        ),
        "provider_stderr_range.log": stderr_range,
    }


def _same_file(stat: os.stat_result, started: InstrumentCaptureStart) -> bool:
    return stat.st_dev == started.stderr_device and stat.st_ino == started.stderr_inode


def _sha256_file_prefix(path: Path, length: int) -> str:
    digest = hashlib.sha256()
    remaining = length
    with path.open("rb") as stream:
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ValueError("provider stderr prefix is incomplete")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def _read_file_prefix(path: Path, length: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(length)
    if len(raw) != length:
        raise ValueError("provider stderr attestation prefix is incomplete")
    return raw


def _read_stderr_range(started: InstrumentCaptureStart) -> tuple[bytes, int]:
    """Read one stable byte range and fail if the path rotates or changes underneath it."""

    with started.stderr_path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not _same_file(opened, started):
            raise ValueError("provider stderr log rotated during the case")
        if opened.st_size < started.stderr_offset:
            raise ValueError("provider stderr log was truncated during the case")
        if _sha256_file_prefix(started.stderr_path, started.stderr_offset) != (
            started.stderr_prefix_sha256
        ):
            raise ValueError("provider stderr prefix changed during the case")
        expected_length = opened.st_size - started.stderr_offset
        stream.seek(started.stderr_offset)
        stderr_range = stream.read(expected_length)
        finalized = os.fstat(stream.fileno())
    current = started.stderr_path.stat()
    if not _same_file(finalized, started) or not _same_file(current, started):
        raise ValueError("provider stderr log rotated during final capture")
    if finalized.st_size != opened.st_size or current.st_size != opened.st_size:
        raise ValueError("provider stderr log changed during final capture")
    if _sha256_file_prefix(started.stderr_path, started.stderr_offset) != (
        started.stderr_prefix_sha256
    ):
        raise ValueError("provider stderr prefix changed during final capture")
    if len(stderr_range) != expected_length:
        raise ValueError("provider stderr byte range is incomplete")
    return stderr_range, opened.st_size


def _sha256(raw: bytes) -> str:
    return sha256_bytes(raw)


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_exclusive(path: Path, raw: bytes, *, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(temporary, flags, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.link(temporary, path)
    except FileExistsError as exc:
        raise ValueError(f"{label} already exists") from exc
    finally:
        temporary.unlink(missing_ok=True)
    if os.name != "nt":
        directory = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


@contextmanager
def _run_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _reference(root: Path, path: Path, raw: bytes) -> dict[str, str]:
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": _sha256(raw),
    }


def _write_content_addressed(
    root: Path,
    directory: Path,
    raw: bytes,
    *,
    suffix: str,
) -> dict[str, str]:
    digest = _sha256(raw)
    path = directory / f"{digest}.{suffix}"
    try:
        _write_exclusive(path, raw, label="diagnostic artifact")
    except ValueError:
        try:
            existing = path.read_bytes()
        except FileNotFoundError:
            raise
        if existing != raw:
            raise ValueError("content-addressed diagnostic artifact collision") from None
    return {"path": path.relative_to(root).as_posix(), "sha256": digest}


def _pinned_path(root: Path, raw_path: Any, *, label: str, scope: str) -> Path:
    if not isinstance(raw_path, str):
        raise ValueError(f"{label} reference is invalid")
    path = (root / raw_path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"{label} path escapes the {scope}")
    return path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_pinned(root: Path, reference: Mapping[str, Any], *, label: str) -> Path:
    digest = reference.get("sha256")
    if not isinstance(digest, str):
        raise ValueError(f"{label} reference is invalid")
    path = _pinned_path(root, reference.get("path"), label=label, scope="diagnostic root")
    if _sha256_file(path) != digest:
        raise ValueError(f"{label} artifact digest mismatch")
    return path


def _read_pinned(root: Path, reference: Mapping[str, Any], *, label: str) -> bytes:
    return _verify_pinned(root, reference, label=label).read_bytes()


def _repo_artifact(root: Path, reference: Mapping[str, Any], *, label: str) -> Path:
    digest = reference.get("sha256")
    if not isinstance(digest, str):
        raise ValueError(f"{label} reference is invalid")
    path = _pinned_path(root, reference.get("path"), label=label, scope="repository")
    if _sha256_file(path) != digest:
        raise ValueError(f"{label} digest mismatch")
    return path


def _expanded_schedule(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    schedule = spec.get("schedule")
    if not isinstance(schedule, dict) or schedule.get("algorithm") != "balanced_latin_square":
        raise ValueError("diagnostic schedule must use balanced_latin_square")
    case_order = schedule.get("case_order")
    arm_order = schedule.get("arm_order")
    repetitions = schedule.get("repetitions")
    if not isinstance(case_order, list) or not isinstance(arm_order, list) or repetitions != 1:
        raise ValueError("diagnostic schedule requires case_order, arm_order, and one repetition")
    if len(set(case_order)) != len(case_order) or len(set(arm_order)) != len(arm_order):
        raise ValueError("diagnostic schedule case and arm orders must be unique")
    rows = [arm_order[index:] + arm_order[:index] for index in range(len(arm_order))]
    if len(arm_order) % 2:
        rows.extend(list(reversed(row)) for row in rows.copy())
    expanded = []
    for case_index, case_id in enumerate(case_order):
        for arm_id in rows[case_index % len(rows)]:
            expanded.append(
                {
                    "sequence": len(expanded) + 1,
                    "case_id": case_id,
                    "arm_id": arm_id,
                    "repetition": 1,
                }
            )
    return expanded


def _warmup_schedule(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    schedule = spec["schedule"]
    warmup_count = schedule.get("warmup", {}).get("per_arm", 0)
    if warmup_count == 0:
        return []
    case_id = schedule["case_order"][0]
    return [
        {
            "sequence": sequence,
            "case_id": case_id,
            "arm_id": arm_id,
            "repetition": 0,
            "excluded_from_analysis": True,
        }
        for sequence, arm_id in enumerate(schedule["arm_order"], start=1)
    ]


def _execution_schedule(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [*_warmup_schedule(spec), *_expanded_schedule(spec)]


def _validate_derived(spec: Mapping[str, Any], derived: Mapping[str, Any]) -> None:
    contract = spec.get("derived_contract")
    if not isinstance(contract, dict):
        return
    validators = {
        "boolean": lambda value: isinstance(value, bool),
        "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
        "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
        "string": lambda value: isinstance(value, str) and bool(value),
    }
    for field, kind in contract.items():
        validator = validators.get(kind)
        if validator is None or field not in derived or not validator(derived[field]):
            raise ValueError(f"diagnostic derived field {field} does not satisfy {kind}")


def _load_diagnostic_spec(
    root: Path,
    reference: Mapping[str, str],
    *,
    experiment_id: str,
) -> dict[str, Any]:
    path = _repo_artifact(root, reference, label="diagnostic spec")
    try:
        spec = json.loads(path.read_bytes())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("diagnostic spec is not valid JSON") from exc
    if (
        not isinstance(spec, dict)
        or spec.get("schema_version") != DIAGNOSTIC_SPEC_SCHEMA
        or spec.get("experiment_id") != experiment_id
    ):
        raise ValueError("diagnostic spec identity is invalid")
    return spec


def _diagnostic_run_root(root: Path, spec: Mapping[str, Any], experiment_id: str) -> Path:
    if _SAFE_EXPERIMENT_ID.fullmatch(experiment_id) is None:
        raise ValueError("diagnostic experiment_id is not a safe path segment")
    diagnostic_root = spec.get("diagnostic_root")
    if not isinstance(diagnostic_root, str):
        raise ValueError("diagnostic_root is invalid")
    allowed_root = (root / "lab/eval_v2/diagnostic_runs").resolve()
    resolved_root = (root / diagnostic_root).resolve()
    if resolved_root != allowed_root:
        raise ValueError("diagnostic_root must be lab/eval_v2/diagnostic_runs")
    run_root = (resolved_root / experiment_id).resolve()
    if not run_root.is_relative_to(resolved_root) or run_root == resolved_root:
        raise ValueError("diagnostic run root escapes its namespace")
    return run_root


def _diagnostic_runtime_config(
    base_config: RuntimeConfig,
    arm: Mapping[str, Any],
    runtime_pins: Mapping[str, Any],
) -> RuntimeConfig:
    updates: dict[str, Any] = {
        "model": arm["model"],
        "model_digest": arm["model_digest"],
        "context_window_tokens": arm["requested_context_tokens"],
        "endpoint": runtime_pins.get("endpoint", base_config.endpoint),
    }
    identity_contract = runtime_pins.get("runtime_identity_contract")
    if identity_contract is None:
        return base_config.model_copy(update=updates)
    if identity_contract != "complete_runtime_config/v1":
        raise ValueError("diagnostic runtime identity contract is unsupported")
    config_fields = {
        "provider",
        "provider_implementation",
        "endpoint",
        "decoding",
        "max_model_calls",
        "max_total_tokens",
        "timeout_seconds",
    }
    allowed_fields = config_fields | {
        "runtime_identity_contract",
        "ollama",
        "gpu",
        "capacity_arm",
    }
    if not config_fields.issubset(runtime_pins) or not set(runtime_pins).issubset(allowed_fields):
        raise ValueError(
            "diagnostic complete runtime pins are incomplete or contain unknown fields"
        )
    updates.update({field: runtime_pins[field] for field in config_fields})
    payload = base_config.model_dump(mode="json")
    payload.update(updates)
    return RuntimeConfig.model_validate(payload)


def _load_pinned_journal_records(
    root: Path,
    journal_paths: list[Path],
    *,
    label: str,
) -> list[dict[str, Any]]:
    return [
        json.loads(
            _verify_pinned(
                root,
                json.loads(path.read_bytes()).get("record", {}),
                label=label,
            ).read_bytes()
        )
        for path in journal_paths
    ]


def _verify_restart_provenance(root: Path, restart: Mapping[str, Any]) -> dict[str, Any]:
    common = {"experiment_id", "reason", "journal_head"}
    stop_keys = {"stopped_record", "stopped_abort"}.intersection(restart)
    reason = restart.get("reason")
    if (
        set(restart) != common | stop_keys
        or len(stop_keys) != 1
        or not isinstance(reason, str)
        or not reason.strip()
    ):
        raise ValueError("diagnostic restart provenance is invalid")
    predecessor_id = restart.get("experiment_id")
    if not isinstance(predecessor_id, str) or _SAFE_EXPERIMENT_ID.fullmatch(predecessor_id) is None:
        raise ValueError("diagnostic restart predecessor is invalid")
    journal_path = _repo_artifact(
        root,
        restart["journal_head"],
        label="diagnostic restart journal head",
    )
    if "stopped_abort" in restart:
        return _verify_abort_restart_provenance(
            root,
            predecessor_id=predecessor_id,
            abort_reference=restart["stopped_abort"],
            journal_path=journal_path,
        )
    record_path = _repo_artifact(
        root,
        restart["stopped_record"],
        label="diagnostic restart stopped record",
    )
    record = json.loads(record_path.read_bytes())
    journal = json.loads(journal_path.read_bytes())
    if (
        record.get("schema_version") != DIAGNOSTIC_RECORD_SCHEMA
        or record.get("experiment_id") != predecessor_id
        or record.get("ownership") != "apparatus"
        or record.get("included_in_analysis") is not False
        or journal.get("schema_version") != DIAGNOSTIC_JOURNAL_SCHEMA
        or journal.get("experiment_id") != predecessor_id
        or journal.get("record") != dict(restart["stopped_record"])
    ):
        raise ValueError("diagnostic restart does not bind an excluded apparatus stop")
    predecessor_spec_reference = record.get("spec")
    if not isinstance(predecessor_spec_reference, dict):
        raise ValueError("diagnostic restart predecessor spec is missing")
    predecessor_spec = _load_diagnostic_spec(
        root,
        predecessor_spec_reference,
        experiment_id=predecessor_id,
    )
    predecessor_root = _diagnostic_run_root(root, predecessor_spec, predecessor_id)
    journal_paths = sorted((predecessor_root / "journal").glob("*.json"))
    if not journal_paths or journal_paths[-1].resolve() != journal_path:
        raise ValueError("diagnostic restart journal head is not current")
    state = reconcile_diagnostic_run(
        root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_reference,
    )
    if state["stopped"] is not True or state["coordinates"][-1] != record["coordinate"]:
        raise ValueError("diagnostic restart predecessor is not stopped at the pinned record")
    return predecessor_spec


def _verify_abort_restart_provenance(
    root: Path,
    *,
    predecessor_id: str,
    abort_reference: Mapping[str, Any],
    journal_path: Path,
) -> dict[str, Any]:
    if not isinstance(abort_reference, Mapping):
        raise ValueError("diagnostic restart stopped abort reference is invalid")
    abort_path = _repo_artifact(
        root,
        abort_reference,
        label="diagnostic restart stopped abort",
    )
    abort = json.loads(abort_path.read_bytes())
    predecessor_spec_reference = abort.get("spec")
    attempt_reference = abort.get("attempt")
    if (
        abort.get("schema_version") != DIAGNOSTIC_ABORT_SCHEMA
        or abort.get("experiment_id") != predecessor_id
        or not isinstance(predecessor_spec_reference, dict)
        or not isinstance(attempt_reference, dict)
        or not isinstance(abort.get("stage"), str)
        or not abort["stage"]
        or not isinstance(abort.get("error"), str)
        or not abort["error"]
    ):
        raise ValueError("diagnostic restart stopped abort identity is invalid")
    predecessor_spec = _load_diagnostic_spec(
        root,
        predecessor_spec_reference,
        experiment_id=predecessor_id,
    )
    predecessor_root = _diagnostic_run_root(root, predecessor_spec, predecessor_id)
    journal_paths = sorted((predecessor_root / "journal").glob("*.json"))
    if not journal_paths or journal_paths[-1].resolve() != journal_path:
        raise ValueError("diagnostic restart journal head is not current")
    attempts = _load_attempts(
        root,
        predecessor_root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_reference,
    )
    aborts = _load_aborts(
        root,
        predecessor_root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_reference,
    )
    if (
        not aborts
        or aborts[-1]["reference"] != dict(abort_reference)
        or not attempts
        or attempts[-1]["reference"] != dict(attempt_reference)
    ):
        raise ValueError("diagnostic restart does not bind the active abort")
    attempt = attempts[-1]
    if (
        abort.get("attempt") != dict(attempt_reference)
        or abort.get("sequence") != attempt.get("sequence")
        or abort.get("coordinate") != attempt.get("coordinate")
    ):
        raise ValueError("diagnostic restart abort and attempt identities differ")
    records = _load_records(
        root,
        predecessor_root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_reference,
        permitted_orphan_records=tuple(abort.get("orphan_records") or ()),
    )
    if any(record.get("included_in_analysis") is not False for record in records):
        raise ValueError("diagnostic restart predecessor contains an analyzed record")
    schedule = _execution_schedule(predecessor_spec)
    if len(records) >= len(schedule):
        raise ValueError("diagnostic restart abort has no unresolved scheduled coordinate")
    expected_coordinate = (
        f"{schedule[len(records)]['case_id']}|{schedule[len(records)]['arm_id']}|"
        f"{schedule[len(records)]['repetition']}"
    )
    state = reconcile_diagnostic_run(
        root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_reference,
    )
    if (
        state["stopped"] is not True
        or state["record_count"] != len(records)
        or abort["coordinate"] != expected_coordinate
        or state["stop_reason"] != f"{abort['stage']}: {abort['error']}"
    ):
        raise ValueError("diagnostic restart predecessor is not stopped at the pinned abort")
    return predecessor_spec


def _verify_abort_restart_equivalence(
    successor: Mapping[str, Any],
    predecessor: Mapping[str, Any],
) -> None:
    """Allow apparatus-only corrections while freezing every scientific field."""

    successor_copy = json.loads(json.dumps(successor))
    predecessor_copy = json.loads(json.dumps(predecessor))
    for item in (successor_copy, predecessor_copy):
        item.pop("experiment_id", None)
        item.pop("restart_of", None)
        item.pop("protocol_correction_of", None)
        pins = item.get("runtime_pins")
        if not isinstance(pins, dict):
            raise ValueError("diagnostic restart runtime pins are invalid")
        pins.pop("runtime_identity_contract", None)
        ollama = pins.get("ollama")
        if not isinstance(ollama, dict):
            raise ValueError("diagnostic restart Ollama pins are invalid")
        ollama.setdefault("max_loaded_models", 1)
        for arm in item.get("arms", []):
            if isinstance(arm, dict) and "runtime_fingerprint" in arm:
                arm["runtime_fingerprint"] = "<endpoint-derived>"

    successor_endpoint = successor_copy["runtime_pins"].pop("endpoint", None)
    predecessor_endpoint = predecessor_copy["runtime_pins"].pop("endpoint", None)
    try:
        successor_url = urlsplit(successor_endpoint)
        predecessor_url = urlsplit(predecessor_endpoint)
    except (TypeError, ValueError) as exc:
        raise ValueError("diagnostic restart provider endpoint is invalid") from exc
    if (
        successor_url.scheme != predecessor_url.scheme
        or successor_url.hostname != predecessor_url.hostname
        or successor_url.path.rstrip("/") != predecessor_url.path.rstrip("/")
        or successor_url.query
        or successor_url.fragment
        or predecessor_url.query
        or predecessor_url.fragment
        or successor_url.port is None
        or predecessor_url.port is None
        or successor_url.port == predecessor_url.port
    ):
        raise ValueError("diagnostic abort restart must change only the provider port")
    if successor_copy != predecessor_copy:
        raise ValueError("diagnostic abort restart changes the frozen scientific protocol")


def _verify_protocol_correction_provenance(
    root: Path,
    correction: Mapping[str, Any],
) -> None:
    required = {"experiment_id", "reason", "spec", "journal_head"}
    reason = correction.get("reason")
    if set(correction) != required or not isinstance(reason, str) or not reason.strip():
        raise ValueError("diagnostic protocol correction provenance is invalid")
    predecessor_id = correction.get("experiment_id")
    if not isinstance(predecessor_id, str) or _SAFE_EXPERIMENT_ID.fullmatch(predecessor_id) is None:
        raise ValueError("diagnostic protocol correction predecessor is invalid")
    predecessor_spec_reference = correction.get("spec")
    if not isinstance(predecessor_spec_reference, dict):
        raise ValueError("diagnostic protocol correction predecessor spec is missing")
    predecessor_spec = _load_diagnostic_spec(
        root,
        predecessor_spec_reference,
        experiment_id=predecessor_id,
    )
    predecessor_root = _diagnostic_run_root(root, predecessor_spec, predecessor_id)
    journal_path = _repo_artifact(
        root,
        correction["journal_head"],
        label="diagnostic protocol correction journal head",
    )
    journal_paths = sorted((predecessor_root / "journal").glob("*.json"))
    if not journal_paths or journal_paths[-1].resolve() != journal_path:
        raise ValueError("diagnostic protocol correction journal head is not current")
    state = reconcile_diagnostic_run(
        root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_reference,
    )
    if state["stopped"] is True or state["complete"] is True:
        raise ValueError(
            "diagnostic protocol correction predecessor must be incomplete and healthy"
        )
    records = _load_pinned_journal_records(
        root,
        journal_paths,
        label="diagnostic protocol correction record",
    )
    if any(record.get("included_in_analysis") is not False for record in records):
        raise ValueError("diagnostic protocol correction predecessor contains an analyzed record")


def _verify_context_recipe(root: Path, arm: Mapping[str, Any]) -> None:
    requested_context = arm.get("requested_context_tokens")
    if not isinstance(requested_context, int) or isinstance(requested_context, bool):
        raise ValueError(f"diagnostic arm {arm.get('arm_id')} requested context is invalid")
    reference = arm.get("model_recipe")
    if not isinstance(reference, dict):
        raise ValueError(f"diagnostic arm {arm.get('arm_id')} model recipe is not pinned")
    recipe_path = _repo_artifact(root, reference, label="diagnostic model recipe")
    try:
        recipe = recipe_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("diagnostic model recipe is not UTF-8") from exc
    declared_contexts = re.findall(
        r"^\s*PARAMETER\s+num_ctx\s+([0-9]+)\s*(?:#.*)?$",
        recipe,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if len(declared_contexts) != 1:
        raise ValueError("diagnostic model recipe must declare exactly one num_ctx parameter")
    recipe_context = int(declared_contexts[0])
    if recipe_context != requested_context:
        raise ValueError(
            f"diagnostic arm {arm.get('arm_id')} declares num_ctx {requested_context} "
            f"but recipe pins {recipe_context}"
        )


def _decode_attested_bytes(reference: Mapping[str, Any], *, label: str) -> bytes:
    if set(reference) != {"encoding", "bytes", "sha256"}:
        raise ValueError(f"{label} byte attestation is invalid")
    encoded = reference.get("bytes")
    digest = reference.get("sha256")
    if reference.get("encoding") != "base64" or not isinstance(encoded, str):
        raise ValueError(f"{label} byte attestation is invalid")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError(f"{label} digest is invalid")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{label} bytes are not valid base64") from exc
    if _sha256(raw) != digest:
        raise ValueError(f"{label} bytes do not match the pinned digest")
    return raw


def _decode_attested_manifest(reference: Mapping[str, Any], *, label: str) -> dict[str, Any]:
    raw = _decode_attested_bytes(reference, label=label)
    try:
        manifest = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is not valid JSON") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"{label} is not a JSON object")
    return manifest


def _ollama_manifest_layer(
    manifest: Mapping[str, Any],
    media_type: str,
    *,
    label: str,
) -> Mapping[str, Any]:
    layers = manifest.get("layers")
    if not isinstance(layers, list):
        raise ValueError(f"{label} layers are invalid")
    matches = [
        layer
        for layer in layers
        if isinstance(layer, dict) and layer.get("mediaType") == media_type
    ]
    if len(matches) != 1:
        raise ValueError(f"{label} must contain exactly one {media_type} layer")
    return matches[0]


def _recipe_from_source(root: Path, reference: Mapping[str, Any]) -> str:
    recipe_path = _repo_artifact(root, reference, label="diagnostic model recipe")
    try:
        recipe = recipe_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("diagnostic model recipe is not UTF-8") from exc
    sources = re.findall(
        r"^\s*FROM\s+(\S+)\s*(?:#.*)?$",
        recipe,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if len(sources) != 1:
        raise ValueError("diagnostic model recipe must declare exactly one FROM source")
    return sources[0]


def _verify_ollama_build_attestation(root: Path, arm: Mapping[str, Any]) -> None:
    arm_id = arm.get("arm_id")
    reference = arm.get("build_attestation")
    if not isinstance(reference, dict):
        raise ValueError(f"diagnostic arm {arm_id} build attestation is not pinned")
    path = _repo_artifact(root, reference, label="diagnostic Ollama build attestation")
    try:
        attestation = json.loads(path.read_bytes())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("diagnostic Ollama build attestation is not valid JSON") from exc
    required = {
        "schema_version",
        "model",
        "model_digest",
        "recipe",
        "manifest",
        "model_layer",
        "parameter_layer",
        "requested_context_tokens",
        "effective_context_tokens",
        "source",
    }
    if not isinstance(attestation, dict) or set(attestation) != required:
        raise ValueError(f"diagnostic arm {arm_id} build attestation is invalid")
    if attestation.get("schema_version") != "ollama-model-build-attestation/v1":
        raise ValueError(f"diagnostic arm {arm_id} build attestation schema is unsupported")

    requested_context = arm.get("requested_context_tokens")
    model_digest = arm.get("model_digest")
    recipe_reference = arm.get("model_recipe")
    if (
        attestation.get("model") != arm.get("model")
        or attestation.get("model_digest") != model_digest
        or attestation.get("recipe") != recipe_reference
        or attestation.get("requested_context_tokens") != requested_context
        or attestation.get("effective_context_tokens") != requested_context
    ):
        raise ValueError(f"diagnostic arm {arm_id} build attestation differs from the arm")
    if not isinstance(model_digest, str) or re.fullmatch(r"[0-9a-f]{64}", model_digest) is None:
        raise ValueError(f"diagnostic arm {arm_id} model digest is invalid")
    if not isinstance(recipe_reference, dict):
        raise ValueError(f"diagnostic arm {arm_id} model recipe is not pinned")
    _verify_context_recipe(root, arm)
    recipe_source = _recipe_from_source(root, recipe_reference)

    manifest_reference = attestation["manifest"]
    if not isinstance(manifest_reference, dict):
        raise ValueError(f"diagnostic arm {arm_id} manifest attestation is invalid")
    manifest = _decode_attested_manifest(
        manifest_reference,
        label=f"diagnostic arm {arm_id} Ollama manifest",
    )
    if manifest_reference["sha256"] != model_digest:
        raise ValueError(f"diagnostic arm {arm_id} manifest digest differs from the model digest")

    model_layer = _ollama_manifest_layer(
        manifest,
        "application/vnd.ollama.image.model",
        label=f"diagnostic arm {arm_id} Ollama manifest",
    )
    expected_model_layer = {
        "media_type": model_layer.get("mediaType"),
        "digest": model_layer.get("digest"),
        "size": model_layer.get("size"),
    }
    if attestation["model_layer"] != expected_model_layer:
        raise ValueError(f"diagnostic arm {arm_id} model layer attestation is invalid")

    parameter_layer = _ollama_manifest_layer(
        manifest,
        "application/vnd.ollama.image.params",
        label=f"diagnostic arm {arm_id} Ollama manifest",
    )
    parameter_attestation = attestation["parameter_layer"]
    parameter_required = {"media_type", "digest", "size", "encoding", "bytes", "num_ctx"}
    if (
        not isinstance(parameter_attestation, dict)
        or set(parameter_attestation) != parameter_required
    ):
        raise ValueError(f"diagnostic arm {arm_id} parameter layer attestation is invalid")
    if (
        parameter_attestation["media_type"] != parameter_layer.get("mediaType")
        or parameter_attestation["digest"] != parameter_layer.get("digest")
        or parameter_attestation["size"] != parameter_layer.get("size")
        or parameter_attestation["num_ctx"] != requested_context
    ):
        raise ValueError(f"diagnostic arm {arm_id} parameter layer differs from the manifest")
    parameter_digest = parameter_attestation["digest"]
    if (
        not isinstance(parameter_digest, str)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", parameter_digest) is None
    ):
        raise ValueError(f"diagnostic arm {arm_id} parameter layer digest is invalid")
    parameter_bytes_reference = {
        "encoding": parameter_attestation["encoding"],
        "bytes": parameter_attestation["bytes"],
        "sha256": parameter_digest.removeprefix("sha256:"),
    }
    parameter_bytes = _decode_attested_bytes(
        parameter_bytes_reference,
        label=f"diagnostic arm {arm_id} Ollama parameter layer",
    )
    if len(parameter_bytes) != parameter_attestation["size"]:
        raise ValueError(f"diagnostic arm {arm_id} parameter layer size is invalid")
    try:
        parameters = json.loads(parameter_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"diagnostic arm {arm_id} parameter layer is not valid JSON") from exc
    if parameters != {"num_ctx": requested_context}:
        raise ValueError(f"diagnostic arm {arm_id} parameter layer num_ctx is invalid")

    source = attestation["source"]
    if not isinstance(source, dict):
        raise ValueError(f"diagnostic arm {arm_id} build source is invalid")
    if source.get("kind") == "raw_gguf":
        if set(source) != {"kind", "artifact", "sha256"}:
            raise ValueError(f"diagnostic arm {arm_id} raw GGUF source is invalid")
        source_digest = source.get("sha256")
        artifact = source.get("artifact")
        if (
            not isinstance(artifact, str)
            or not artifact
            or not isinstance(source_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", source_digest) is None
            or recipe_source != f"./{artifact}"
        ):
            raise ValueError(f"diagnostic arm {arm_id} raw GGUF source is invalid")
        if f"sha256:{source_digest}" != model_layer.get("digest"):
            raise ValueError(
                f"diagnostic arm {arm_id} raw GGUF source differs from the model layer"
            )
    elif source.get("kind") == "ollama_model":
        source_required = {
            "kind",
            "model",
            "model_digest",
            "manifest",
            "model_layer_digest",
        }
        if set(source) != source_required or recipe_source != source.get("model"):
            raise ValueError(f"diagnostic arm {arm_id} parent Ollama model source is invalid")
        parent_reference = source.get("manifest")
        parent_digest = source.get("model_digest")
        if (
            not isinstance(parent_reference, dict)
            or parent_reference.get("sha256") != parent_digest
        ):
            raise ValueError(f"diagnostic arm {arm_id} parent manifest digest is invalid")
        parent_manifest = _decode_attested_manifest(
            parent_reference,
            label=f"diagnostic arm {arm_id} parent Ollama manifest",
        )
        parent_model_layer = _ollama_manifest_layer(
            parent_manifest,
            "application/vnd.ollama.image.model",
            label=f"diagnostic arm {arm_id} parent Ollama manifest",
        )
        if (
            source.get("model_layer_digest") != parent_model_layer.get("digest")
            or source.get("model_layer_digest") != model_layer.get("digest")
            or model_layer.get("from") != source.get("model")
        ):
            raise ValueError(f"diagnostic arm {arm_id} parent model layer is invalid")
    else:
        raise ValueError(f"diagnostic arm {arm_id} build source kind is unsupported")


def preflight_diagnostic_spec(spec_path: Path, *, repo_root: Path) -> dict[str, Any]:
    """Prove replay eligibility, instrumentation, pins, and deterministic scheduling."""

    root = repo_root.resolve()
    path = spec_path.resolve()
    raw = path.read_bytes()
    spec = json.loads(raw)
    if spec.get("schema_version") != DIAGNOSTIC_SPEC_SCHEMA:
        raise ValueError("unsupported diagnostic spec schema_version")
    if spec.get("replay_policy") != "already_exposed_only":
        raise ValueError("diagnostic replay policy must be already_exposed_only")
    restart = spec.get("restart_of")
    correction = spec.get("protocol_correction_of")
    if restart is not None and correction is not None:
        raise ValueError("diagnostic spec cannot be both a restart and a protocol correction")
    if restart is not None:
        if not isinstance(restart, dict):
            raise ValueError("diagnostic restart provenance is invalid")
        predecessor_spec = _verify_restart_provenance(root, restart)
        if "stopped_abort" in restart:
            _verify_abort_restart_equivalence(spec, predecessor_spec)
    if correction is not None:
        if not isinstance(correction, dict):
            raise ValueError("diagnostic protocol correction provenance is invalid")
        _verify_protocol_correction_provenance(root, correction)
    official_reference = spec.get("official_run_spec")
    official_path = _repo_artifact(root, official_reference, label="official run spec")
    from lab.eval_v2.successor_case_brief import preflight_run_spec, reconcile_run

    official = preflight_run_spec(official_path, repo_root=root, require_all_sealed=False)
    if spec.get("official_run_id") != official.spec.get("run_id"):
        raise ValueError("diagnostic spec official_run_id mismatch")
    official_state = reconcile_run(official)
    submitted = set(official_state["submitted"])
    official_cases = {case.case_id: case for case in official.cases}
    cases = spec.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("diagnostic spec requires cases")
    case_ids = []
    for item in cases:
        if not isinstance(item, dict) or not isinstance(item.get("case_id"), str):
            raise ValueError("diagnostic case is invalid")
        case_id = item["case_id"]
        official_case = official_cases.get(case_id)
        if official_case is None or case_id not in submitted:
            raise ValueError(f"{case_id} is not an officially exposed outcome")
        if item.get("position") != official_case.position:
            raise ValueError(f"{case_id} position differs from the official run")
        case_ids.append(case_id)
    if len(set(case_ids)) != len(case_ids):
        raise ValueError("diagnostic cases must be unique")
    arms = spec.get("arms")
    if not isinstance(arms, list) or not arms:
        raise ValueError("diagnostic spec requires arms")
    arm_ids = [item.get("arm_id") for item in arms if isinstance(item, dict)]
    if len(arm_ids) != len(arms) or any(not isinstance(item, str) for item in arm_ids):
        raise ValueError("diagnostic arm is invalid")
    if len(set(arm_ids)) != len(arm_ids):
        raise ValueError("diagnostic arms must be unique")
    context_recipe_contract = spec.get("context_recipe_contract")
    if context_recipe_contract not in {
        None,
        "pinned_modelfile_num_ctx/v1",
        "pinned_ollama_build_attestation/v1",
    }:
        raise ValueError("diagnostic context recipe contract is unsupported")
    runtime_pins = spec.get("runtime_pins", {})
    if not isinstance(runtime_pins, dict):
        raise ValueError("diagnostic runtime pins are invalid")
    for arm in arms:
        if all(key in arm for key in ("model", "model_digest", "requested_context_tokens")):
            expected_runtime = _diagnostic_runtime_config(
                official.runtime_config,
                arm,
                runtime_pins,
            )
            if arm.get("runtime_fingerprint") != expected_runtime.fingerprint:
                raise ValueError(f"diagnostic arm {arm['arm_id']} runtime fingerprint mismatch")
        if context_recipe_contract == "pinned_modelfile_num_ctx/v1":
            _verify_context_recipe(root, arm)
        elif context_recipe_contract == "pinned_ollama_build_attestation/v1":
            _verify_ollama_build_attestation(root, arm)
    instruments = spec.get("instruments")
    if not isinstance(instruments, dict) or set(instruments) != _REQUIRED_INSTRUMENTS:
        raise ValueError("diagnostic instrument contract is incomplete")
    disabled = sorted(key for key, enabled in instruments.items() if enabled is not True)
    if disabled:
        raise ValueError(f"diagnostic instruments are disabled: {', '.join(disabled)}")
    derived_contract = spec.get("derived_contract")
    if (
        not isinstance(derived_contract, dict)
        or not derived_contract
        or any(
            kind not in {"boolean", "integer", "number", "string"}
            for kind in derived_contract.values()
        )
    ):
        raise ValueError("diagnostic derived outcome contract is invalid")
    stop_policy = spec.get("stop_policy")
    if stop_policy != {
        "apparatus_failure": "stop",
        "automatic_resume": False,
        "trace_insufficiency": "apparatus_failure",
    }:
        raise ValueError("diagnostic stop policy must fail closed without automatic resume")
    schedule = spec.get("schedule") or {}
    if schedule.get("case_order") != case_ids or schedule.get("arm_order") != arm_ids:
        raise ValueError("diagnostic schedule order differs from cases or arms")
    warmup = schedule.get("warmup")
    if warmup != {"per_arm": 1, "excluded_from_analysis": True}:
        raise ValueError("diagnostic schedule requires one excluded warmup per arm")
    expanded = _expanded_schedule(spec)
    diagnostic_root = spec.get("diagnostic_root")
    if not isinstance(diagnostic_root, str):
        raise ValueError("diagnostic_root is invalid")
    resolved_diagnostic_root = (root / diagnostic_root).resolve()
    allowed_root = (root / "lab/eval_v2/diagnostic_runs").resolve()
    if not resolved_diagnostic_root.is_relative_to(allowed_root):
        raise ValueError("diagnostic_root must stay inside lab/eval_v2/diagnostic_runs")
    dependency = spec.get("dependency")
    blocked_reason = None
    if isinstance(dependency, dict) and dependency.get("resolved_arm_id") is None:
        predecessor = dependency.get("experiment_id", "predecessor")
        blocked_reason = f"{predecessor} winner is not pinned"
    elif isinstance(dependency, dict):
        _verify_dependency(root, dependency)
    return {
        "spec": spec,
        "spec_reference": {
            "path": path.relative_to(root).as_posix(),
            "sha256": _sha256(raw),
        },
        "admissible": blocked_reason is None,
        "blocked_reason": blocked_reason,
        "official_outcomes_verified": len(case_ids),
        "warmup_schedule": _warmup_schedule(spec),
        "expanded_schedule": expanded,
        "execution_schedule": _execution_schedule(spec),
        "diagnostic_root": resolved_diagnostic_root,
    }


def _load_records(
    root: Path,
    run_root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
    permitted_orphan_records: tuple[Mapping[str, str], ...] = (),
) -> list[dict[str, Any]]:
    spec = _load_diagnostic_spec(root, spec_reference, experiment_id=experiment_id)
    required_instruments = _required_instrument_artifacts(spec)
    journal_paths = sorted((run_root / "journal").glob("*.json"))
    records: list[dict[str, Any]] = []
    referenced_record_paths: set[Path] = set()
    predecessor: Mapping[str, str] | None = None
    coordinates: set[str] = set()
    for sequence, journal_path in enumerate(journal_paths, start=1):
        journal_raw = journal_path.read_bytes()
        journal = json.loads(journal_raw)
        if (
            journal.get("schema_version") != DIAGNOSTIC_JOURNAL_SCHEMA
            or journal.get("experiment_id") != experiment_id
            or journal.get("sequence") != sequence
            or journal.get("predecessor") != predecessor
            or journal.get("spec") != dict(spec_reference)
        ):
            raise ValueError("diagnostic journal is not a valid append-only chain")
        record_path = _verify_pinned(
            root,
            journal.get("record", {}),
            label="diagnostic record",
        )
        referenced_record_paths.add(record_path)
        record_raw = record_path.read_bytes()
        record = json.loads(record_raw)
        if (
            record.get("schema_version") != DIAGNOSTIC_RECORD_SCHEMA
            or record.get("experiment_id") != experiment_id
            or record.get("sequence") != sequence
            or record.get("spec") != dict(spec_reference)
        ):
            raise ValueError("diagnostic record disagrees with its journal")
        coordinate = record.get("coordinate")
        if not isinstance(coordinate, str) or coordinate in coordinates:
            raise ValueError("duplicate diagnostic coordinate")
        coordinates.add(coordinate)
        artifacts = record.get("untrusted_artifacts") or {}
        runtime_path = _verify_pinned(
            root,
            artifacts.get("runtime_result", {}),
            label="runtime result",
        )
        try:
            runtime_result = ResearchRunResult.model_validate_json(runtime_path.read_bytes())
        except Exception as exc:
            raise ValueError("pinned runtime result violates its contract") from exc
        if record.get("model_call_traces") != [
            trace.model_dump(mode="json") for trace in runtime_result.model_call_traces
        ] or record.get("provider_call_traces") != [
            trace.model_dump(mode="json") for trace in runtime_result.provider_call_traces
        ]:
            raise ValueError("diagnostic record traces disagree with the pinned runtime result")
        if (
            runtime_result.status is RunStatus.APPARATUS_FAILURE
            and record.get("ownership") != "apparatus"
        ):
            raise ValueError("runtime apparatus failure is not apparatus-owned")
        for response in artifacts.get("provider_responses", []):
            _verify_pinned(root, response, label="provider response")
        instruments = artifacts.get("instruments")
        if not isinstance(instruments, dict) or set(instruments) != required_instruments:
            raise ValueError("instrument artifact references are incomplete")
        for name, reference in instruments.items():
            _verify_pinned(root, reference, label=f"instrument {name}")
        records.append(record)
        predecessor = _reference(root, journal_path, journal_raw)
    permitted_orphan_paths = {
        _verify_pinned(root, reference, label="aborted orphan diagnostic record")
        for reference in permitted_orphan_records
    }
    actual_record_paths = {path.resolve() for path in (run_root / "records").glob("*.json")}
    if actual_record_paths != referenced_record_paths | permitted_orphan_paths:
        raise ValueError("diagnostic record exists without a matching journal entry")
    return records


def _orphan_records_for_attempt(
    root: Path,
    run_root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
    attempt_reference: Mapping[str, str],
) -> tuple[dict[str, str], ...]:
    referenced_paths = {
        _verify_pinned(
            root,
            json.loads(path.read_bytes()).get("record", {}),
            label="diagnostic record",
        )
        for path in (run_root / "journal").glob("*.json")
    }
    actual_paths = {path.resolve() for path in (run_root / "records").glob("*.json")}
    orphan_paths = actual_paths - referenced_paths
    if len(orphan_paths) > 1:
        raise ValueError("multiple orphan diagnostic records exist")
    references = []
    for path in orphan_paths:
        raw = path.read_bytes()
        record = json.loads(raw)
        if (
            record.get("schema_version") != DIAGNOSTIC_RECORD_SCHEMA
            or record.get("experiment_id") != experiment_id
            or record.get("spec") != dict(spec_reference)
            or record.get("attempt") != dict(attempt_reference)
        ):
            raise ValueError("orphan diagnostic record does not bind the active attempt")
        references.append(_reference(root, path, raw))
    return tuple(references)


def _load_attempts(
    root: Path,
    run_root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
) -> list[dict[str, Any]]:
    attempts = []
    for sequence, path in enumerate(sorted((run_root / "attempts").glob("*.json")), start=1):
        raw = path.read_bytes()
        attempt = json.loads(raw)
        if (
            attempt.get("schema_version") != DIAGNOSTIC_ATTEMPT_SCHEMA
            or attempt.get("experiment_id") != experiment_id
            or attempt.get("sequence") != sequence
            or attempt.get("spec") != dict(spec_reference)
        ):
            raise ValueError("diagnostic attempt ledger is invalid")
        attempts.append({**attempt, "reference": _reference(root, path, raw)})
    return attempts


def begin_diagnostic_attempt(
    root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
    expected_coordinate: str | None = None,
) -> dict[str, Any]:
    """Durably claim the next preregistered coordinate before invoking the model."""

    resolved_root = root.resolve()
    spec = _load_diagnostic_spec(
        resolved_root,
        spec_reference,
        experiment_id=experiment_id,
    )
    if isinstance(spec.get("dependency"), dict):
        _verify_dependency(resolved_root, spec["dependency"])
    run_root = _diagnostic_run_root(resolved_root, spec, experiment_id)
    with _run_lock(run_root / ".diagnostic.lock"):
        records = _load_records(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
        )
        attempts = _load_attempts(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
        )
        if len(attempts) != len(records):
            raise ValueError("diagnostic run has an unresolved attempt and cannot auto-resume")
        if any(record.get("ownership") == "apparatus" for record in records):
            raise ValueError("diagnostic run stopped after an apparatus record")
        schedule = _execution_schedule(spec)
        if len(records) >= len(schedule):
            raise ValueError("diagnostic schedule is already complete")
        item = schedule[len(records)]
        sequence = len(attempts) + 1
        coordinate = f"{item['case_id']}|{item['arm_id']}|{item['repetition']}"
        if expected_coordinate is not None and coordinate != expected_coordinate:
            raise ValueError(
                "diagnostic schedule advanced before the expected coordinate could be claimed"
            )
        attempt = {
            "schema_version": DIAGNOSTIC_ATTEMPT_SCHEMA,
            "experiment_id": experiment_id,
            "sequence": sequence,
            "coordinate": coordinate,
            "case_id": item["case_id"],
            "arm_id": item["arm_id"],
            "repetition": item["repetition"],
            "spec": dict(spec_reference),
        }
        raw = _json_bytes(attempt)
        path = run_root / "attempts" / f"{sequence:08d}_{_sha256(raw)[:12]}.json"
        _write_exclusive(path, raw, label="diagnostic attempt")
        return {**attempt, "reference": _reference(resolved_root, path, raw)}


def abort_diagnostic_attempt(
    root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
    attempt_reference: Mapping[str, str],
    stage: str,
    error: str,
    partial_artifacts: Mapping[str, bytes] | None = None,
) -> dict[str, Any]:
    """Durably seal an active attempt when instrumentation or execution cannot complete."""

    if not stage or not error:
        raise ValueError("diagnostic abort requires stage and error")
    resolved_root = root.resolve()
    spec = _load_diagnostic_spec(
        resolved_root,
        spec_reference,
        experiment_id=experiment_id,
    )
    run_root = _diagnostic_run_root(resolved_root, spec, experiment_id)
    with _run_lock(run_root / ".diagnostic.lock"):
        orphan_records = _orphan_records_for_attempt(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
            attempt_reference=attempt_reference,
        )
        records = _load_records(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
            permitted_orphan_records=orphan_records,
        )
        attempts = _load_attempts(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
        )
        if len(attempts) != len(records) + 1 or attempts[-1]["reference"] != dict(
            attempt_reference
        ):
            raise ValueError("diagnostic abort does not match the active attempt")
        artifact_references = {
            name: _write_content_addressed(
                resolved_root,
                run_root / "aborts" / "artifacts" / name.replace(".", "_"),
                raw,
                suffix="bin",
            )
            for name, raw in sorted((partial_artifacts or {}).items())
        }
        abort = {
            "schema_version": DIAGNOSTIC_ABORT_SCHEMA,
            "experiment_id": experiment_id,
            "sequence": attempts[-1]["sequence"],
            "coordinate": attempts[-1]["coordinate"],
            "spec": dict(spec_reference),
            "attempt": dict(attempt_reference),
            "stage": stage,
            "error": error,
            "orphan_records": list(orphan_records),
            "partial_artifacts": artifact_references,
        }
        raw = _json_bytes(abort)
        path = run_root / "aborts" / f"{abort['sequence']:08d}_{_sha256(raw)[:12]}.json"
        _write_exclusive(path, raw, label="diagnostic abort")
        return {**abort, "reference": _reference(resolved_root, path, raw)}


def _load_aborts(
    root: Path,
    run_root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
) -> list[dict[str, Any]]:
    aborts = []
    for path in sorted((run_root / "aborts").glob("*.json")):
        raw = path.read_bytes()
        abort = json.loads(raw)
        if (
            abort.get("schema_version") != DIAGNOSTIC_ABORT_SCHEMA
            or abort.get("experiment_id") != experiment_id
            or abort.get("spec") != dict(spec_reference)
        ):
            raise ValueError("diagnostic abort ledger is invalid")
        for name, reference in (abort.get("partial_artifacts") or {}).items():
            _verify_pinned(root, reference, label=f"abort artifact {name}")
        for reference in abort.get("orphan_records") or ():
            _verify_pinned(root, reference, label="aborted orphan diagnostic record")
        aborts.append({**abort, "reference": _reference(root, path, raw)})
    return aborts


def _verify_dependency(root: Path, dependency: Mapping[str, Any]) -> None:
    if set(dependency) != {"experiment_id", "resolved_arm_id", "decision"}:
        raise ValueError("diagnostic dependency requires a pinned decision artifact")
    decision_path = _repo_artifact(root, dependency["decision"], label="diagnostic decision")
    decision = json.loads(decision_path.read_bytes())
    predecessor_id = dependency["experiment_id"]
    if (
        not isinstance(decision, dict)
        or decision.get("schema_version") != "bill-case-brief-diagnostic-decision/v1"
        or decision.get("experiment_id") != predecessor_id
        or decision.get("selected_arm_id") != dependency["resolved_arm_id"]
    ):
        raise ValueError("diagnostic dependency decision identity is invalid")
    predecessor_spec_ref = decision.get("spec")
    if not isinstance(predecessor_spec_ref, dict):
        raise ValueError("diagnostic dependency decision has no pinned spec")
    predecessor_spec = _load_diagnostic_spec(
        root,
        predecessor_spec_ref,
        experiment_id=predecessor_id,
    )
    if dependency["resolved_arm_id"] not in {
        arm.get("arm_id") for arm in predecessor_spec.get("arms", []) if isinstance(arm, dict)
    }:
        raise ValueError("diagnostic dependency selected arm is not in predecessor spec")
    run_root = _diagnostic_run_root(root, predecessor_spec, predecessor_id)
    records = _load_records(
        root,
        run_root,
        experiment_id=predecessor_id,
        spec_reference=predecessor_spec_ref,
    )
    if len(records) != len(_execution_schedule(predecessor_spec)) or any(
        record.get("ownership") == "apparatus" for record in records
    ):
        raise ValueError("diagnostic dependency predecessor is incomplete or stopped")
    journal_paths = sorted((run_root / "journal").glob("*.json"))
    if not journal_paths:
        raise ValueError("diagnostic dependency predecessor has no journal")
    journal_raw = journal_paths[-1].read_bytes()
    if decision.get("journal_head") != _reference(root, journal_paths[-1], journal_raw):
        raise ValueError("diagnostic dependency decision journal head mismatch")


def reconcile_diagnostic_run(
    root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
) -> dict[str, Any]:
    """Verify the complete ledger and derive resumability without changing any artifact."""

    resolved_root = root.resolve()
    spec = _load_diagnostic_spec(
        resolved_root,
        spec_reference,
        experiment_id=experiment_id,
    )
    run_root = _diagnostic_run_root(resolved_root, spec, experiment_id)
    attempts = _load_attempts(
        resolved_root,
        run_root,
        experiment_id=experiment_id,
        spec_reference=spec_reference,
    )
    aborts = _load_aborts(
        resolved_root,
        run_root,
        experiment_id=experiment_id,
        spec_reference=spec_reference,
    )
    permitted_orphans = tuple(aborts[-1].get("orphan_records") or ()) if aborts else ()
    records = _load_records(
        resolved_root,
        run_root,
        experiment_id=experiment_id,
        spec_reference=spec_reference,
        permitted_orphan_records=permitted_orphans,
    )
    if len(attempts) not in {len(records), len(records) + 1}:
        raise ValueError("diagnostic attempt and record ledgers disagree")
    for record, attempt in zip(records, attempts):
        if record.get("attempt") != attempt["reference"]:
            raise ValueError("diagnostic record is not bound to its durable attempt")
    unresolved_attempt = attempts[-1] if len(attempts) > len(records) else None
    active_abort = aborts[-1] if aborts else None
    if len(aborts) > 1 or (
        active_abort is not None
        and (
            unresolved_attempt is None
            or active_abort.get("attempt") != unresolved_attempt["reference"]
        )
    ):
        raise ValueError("diagnostic abort does not bind the unresolved attempt")
    stop = next((record for record in records if record.get("ownership") == "apparatus"), None)
    if stop is not None and records[-1] is not stop:
        raise ValueError("diagnostic journal continued after an apparatus record")
    expected = _execution_schedule(spec)
    observed_coordinates = [str(record["coordinate"]) for record in records]
    expected_coordinates = [
        f"{item['case_id']}|{item['arm_id']}|{item['repetition']}" for item in expected
    ]
    if observed_coordinates != expected_coordinates[: len(observed_coordinates)]:
        raise ValueError("diagnostic journal does not follow the preregistered schedule")
    arm_fingerprints = {
        arm["arm_id"]: arm.get("runtime_fingerprint") for arm in spec.get("arms", [])
    }
    if any(
        record.get("runtime_fingerprint") != arm_fingerprints.get(record.get("arm_id"))
        for record in records
    ):
        raise ValueError("diagnostic record runtime identity differs from its arm")
    return {
        "experiment_id": experiment_id,
        "record_count": len(records),
        "coordinates": observed_coordinates,
        "complete": len(records) == len(expected) and stop is None and unresolved_attempt is None,
        "next_coordinate": (
            expected_coordinates[len(records)]
            if len(records) < len(expected) and stop is None and unresolved_attempt is None
            else None
        ),
        "stopped": stop is not None or unresolved_attempt is not None,
        "stop_reason": (
            "; ".join(stop["diagnosis"]["reasons"])
            if stop is not None
            else (
                f"{active_abort['stage']}: {active_abort['error']}"
                if active_abort is not None
                else f"unresolved durable attempt {unresolved_attempt['coordinate']}"
                if unresolved_attempt is not None
                else None
            )
        ),
    }


def append_diagnostic_record(
    root: Path,
    *,
    experiment_id: str,
    spec_reference: Mapping[str, str],
    case_id: str,
    arm_id: str,
    repetition: int,
    attempt_reference: Mapping[str, str],
    model_traces: tuple[ModelCallTrace, ...],
    provider_traces: tuple[ProviderCallTrace, ...],
    raw_provider_bodies: Mapping[int, bytes],
    runtime_result_bytes: bytes,
    instrument_artifacts: Mapping[str, bytes],
    parser_error: str | None,
    derived: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist one diagnostic coordinate; apparatus records stop the ledger permanently."""

    if not experiment_id or not case_id or not arm_id or repetition < 0:
        raise ValueError("diagnostic coordinate is invalid")
    if set(spec_reference) != {"path", "sha256"}:
        raise ValueError("diagnostic spec reference must contain path and sha256")
    resolved_root = root.resolve()
    spec = _load_diagnostic_spec(
        resolved_root,
        spec_reference,
        experiment_id=experiment_id,
    )
    if isinstance(spec.get("dependency"), dict):
        _verify_dependency(resolved_root, spec["dependency"])
    run_root = _diagnostic_run_root(resolved_root, spec, experiment_id)
    _validate_derived(spec, derived or {})
    required_instruments = _required_instrument_artifacts(spec)
    if set(instrument_artifacts) != required_instruments:
        raise ValueError("instrument artifact contract is incomplete")
    for name in required_instruments.difference({"provider_stderr_range.log"}):
        if not instrument_artifacts[name]:
            raise ValueError(f"instrument artifact {name} is empty")
    try:
        probe = json.loads(instrument_artifacts["instrumentation_probe.json"])
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
        raise ValueError("instrumentation probe is not valid JSON") from exc
    if not isinstance(probe, dict) or probe.get("valid") is not True:
        raise ValueError("instrumentation probe did not pass")
    try:
        capture_binding = json.loads(instrument_artifacts["capture_binding.json"])
        stderr_metadata = json.loads(instrument_artifacts["provider_stderr_range.json"])
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
        raise ValueError("instrument capture metadata is not valid JSON") from exc
    if (
        not isinstance(capture_binding, dict)
        or capture_binding.get("attempt") != dict(attempt_reference)
        or not isinstance(capture_binding.get("started_ns"), int)
        or not isinstance(capture_binding.get("ended_ns"), int)
        or capture_binding["ended_ns"] < capture_binding["started_ns"]
    ):
        raise ValueError("instrument artifacts are not bound to the active attempt")
    before_claim: Mapping[str, Any] = {}
    if _OWNERSHIP_INSTRUMENT_ARTIFACT in required_instruments:
        try:
            provider_ownership = json.loads(instrument_artifacts[_OWNERSHIP_INSTRUMENT_ARTIFACT])
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
            raise ValueError("provider ownership artifact is not valid JSON") from exc
        ownership_stable_fields = {
            "pid",
            "process_create_time_ns",
            "executable",
            "endpoint",
            "listener",
        }
        before_claim = (
            provider_ownership.get("before_claim", {})
            if isinstance(provider_ownership, dict)
            else {}
        )
        after_claim = (
            provider_ownership.get("after_claim", {})
            if isinstance(provider_ownership, dict)
            else {}
        )
        before_invocation = (
            provider_ownership.get("before_invocation", {})
            if isinstance(provider_ownership, dict)
            else {}
        )
        ownership_snapshots = (after_claim, before_invocation)
        ownership_changed = any(
            before_claim.get(field) != snapshot.get(field)
            for snapshot in ownership_snapshots
            for field in ownership_stable_fields
        )
        if (
            not isinstance(provider_ownership, dict)
            or provider_ownership.get("verified") is not True
            or provider_ownership.get("attempt") != dict(attempt_reference)
            or not isinstance(before_claim, dict)
            or not isinstance(after_claim, dict)
            or not isinstance(before_invocation, dict)
            or before_claim.get("verified") is not True
            or after_claim.get("verified") is not True
            or before_invocation.get("verified") is not True
            or ownership_changed
        ):
            raise ValueError("provider ownership artifact is not bound to the active attempt")
    stderr_range = instrument_artifacts["provider_stderr_range.log"]
    if (
        not isinstance(stderr_metadata, dict)
        or stderr_metadata.get("range_sha256") != _sha256(stderr_range)
        or stderr_metadata.get("end_offset", -1) - stderr_metadata.get("start_offset", 0)
        != len(stderr_range)
    ):
        raise ValueError("provider stderr range metadata does not match captured bytes")
    process_snapshots = []
    for name in ("provider_process_before.json", "provider_process_after.json"):
        try:
            snapshot = json.loads(instrument_artifacts[name])
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
            raise ValueError(f"instrument {name} is not valid JSON") from exc
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("models"), list):
            raise ValueError(f"instrument {name} has no model inventory")
        process_snapshots.append(snapshot)
    try:
        runtime_result = ResearchRunResult.model_validate_json(runtime_result_bytes)
    except Exception as exc:
        raise ValueError("runtime result artifact violates the runtime contract") from exc
    if runtime_result.model_call_traces != model_traces:
        raise ValueError("runtime result model-call trace differs from the diagnostic trace")
    if runtime_result.provider_call_traces != provider_traces:
        raise ValueError("runtime result provider-call trace differs from the diagnostic trace")
    runtime_pins = spec.get("runtime_pins") or {}
    if runtime_pins:
        if _OWNERSHIP_INSTRUMENT_ARTIFACT in required_instruments and before_claim.get(
            "endpoint"
        ) != runtime_pins.get("endpoint"):
            raise ValueError("provider ownership endpoint differs from the diagnostic runtime pin")
        provider_version = str(runtime_pins.get("provider_implementation", "")).split()[-1]
        ownership_version = before_claim.get("provider_version", {})
        if _OWNERSHIP_INSTRUMENT_ARTIFACT in required_instruments and (
            not isinstance(ownership_version, dict)
            or ownership_version.get("version") != provider_version
        ):
            raise ValueError("provider ownership version differs from the diagnostic runtime pin")
        if (
            provider_version
            and provider_version.encode() not in instrument_artifacts["provider_identity.txt"]
        ):
            raise ValueError("provider identity differs from the diagnostic runtime pin")
        expected_gpu = runtime_pins.get("gpu")
        if isinstance(expected_gpu, str) and any(
            expected_gpu.encode() not in instrument_artifacts[name]
            for name in ("gpu_before.csv", "gpu_after.csv")
        ):
            raise ValueError("GPU snapshots differ from the diagnostic runtime pin")
        after_names = {
            str(model.get("name", model.get("model", "")))
            if isinstance(model, dict)
            else str(model)
            for model in process_snapshots[-1]["models"]
        }
        if runtime_result.config.model not in after_names:
            raise ValueError("provider process snapshot does not contain the pinned model")
        matching_models = [
            model
            for model in process_snapshots[-1]["models"]
            if isinstance(model, dict)
            and str(model.get("name", model.get("model", ""))) == runtime_result.config.model
        ]
        if runtime_result.config.model_digest is not None and (
            not matching_models
            or matching_models[0].get("digest") != runtime_result.config.model_digest
        ):
            raise ValueError("provider process snapshot model digest differs from the runtime pin")
        if runtime_result.config.context_window_tokens is not None and (
            not matching_models
            or matching_models[0].get("context_length")
            != runtime_result.config.context_window_tokens
        ):
            raise ValueError("provider process context differs from the runtime pin")
        ollama_pins = runtime_pins.get("ollama") or {}
        startup = instrument_artifacts["provider_startup_attestation.log"]
        expected_startup_tokens = {
            "flash_attention": (
                f"OLLAMA_FLASH_ATTENTION:{str(ollama_pins.get('flash_attention')).lower()}"
            ),
            "kv_cache_type": f"OLLAMA_KV_CACHE_TYPE:{ollama_pins.get('kv_cache_type')}",
            "llm_library": f"OLLAMA_LLM_LIBRARY:{ollama_pins.get('llm_library')}",
            "num_parallel": f"OLLAMA_NUM_PARALLEL:{ollama_pins.get('num_parallel')}",
        }
        if any(
            value.encode() not in startup
            for value in expected_startup_tokens.values()
            if not value.endswith(":None")
        ):
            raise ValueError("provider startup log differs from the Ollama runtime pins")
    coordinate = f"{case_id}|{arm_id}|{repetition}"
    with _run_lock(run_root / ".diagnostic.lock"):
        records = _load_records(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
        )
        attempts = _load_attempts(
            resolved_root,
            run_root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
        )
        if len(attempts) != len(records) + 1:
            raise ValueError("diagnostic append requires one unresolved durable attempt")
        active_attempt = attempts[-1]
        if active_attempt["reference"] != dict(attempt_reference):
            raise ValueError("diagnostic append attempt reference is not active")
        if any(record.get("ownership") == "apparatus" for record in records):
            raise ValueError("diagnostic run stopped after an apparatus record")
        execution_schedule = _execution_schedule(spec)
        if len(records) >= len(execution_schedule):
            raise ValueError("diagnostic schedule is already complete")
        expected = execution_schedule[len(records)]
        expected_coordinate = f"{expected['case_id']}|{expected['arm_id']}|{expected['repetition']}"
        if coordinate != expected_coordinate:
            raise ValueError(
                f"diagnostic coordinate is out of schedule; expected {expected_coordinate}"
            )
        if active_attempt["coordinate"] != coordinate:
            raise ValueError("diagnostic append coordinate differs from its durable attempt")
        arm = next(item for item in spec["arms"] if item.get("arm_id") == arm_id)
        expected_fingerprint = arm.get("runtime_fingerprint")
        if (
            not isinstance(expected_fingerprint, str)
            or _SAFE_EXPERIMENT_ID.fullmatch(experiment_id) is None
            or runtime_result.config.fingerprint != expected_fingerprint
        ):
            raise ValueError("runtime identity does not match the diagnostic arm")
        diagnosis = classify_diagnostic_failure(
            model_traces,
            provider_traces,
            parser_error=parser_error,
        )
        provider_references = []
        for trace in provider_traces:
            raw = raw_provider_bodies.get(trace.sequence)
            if trace.response_received:
                if raw is None or _sha256(raw) != trace.response_body.sha256:
                    raise ValueError(
                        f"raw provider response {trace.sequence} does not match its trace digest"
                    )
                reference = _write_content_addressed(
                    resolved_root,
                    run_root / "untrusted" / "provider_responses",
                    raw,
                    suffix="json",
                )
                provider_references.append({"sequence": trace.sequence, **reference})
            elif raw is not None:
                raise ValueError(f"provider response {trace.sequence} was not received")
        runtime_reference = _write_content_addressed(
            resolved_root,
            run_root / "untrusted" / "runtime_results",
            runtime_result_bytes,
            suffix="json",
        )
        instrument_references = {}
        for name in sorted(instrument_artifacts):
            instrument_references[name] = _write_content_addressed(
                resolved_root,
                run_root / "instruments" / name.replace(".", "_"),
                instrument_artifacts[name],
                suffix="bin",
            )
        sequence = len(records) + 1
        ownership = (
            "apparatus"
            if runtime_result.status is RunStatus.APPARATUS_FAILURE
            or diagnosis.mode
            in {DiagnosticFailureMode.INSUFFICIENT_TRACE, DiagnosticFailureMode.PROVIDER_ERROR}
            else "diagnostic"
        )
        record = {
            "schema_version": DIAGNOSTIC_RECORD_SCHEMA,
            "experiment_id": experiment_id,
            "sequence": sequence,
            "coordinate": coordinate,
            "case_id": case_id,
            "arm_id": arm_id,
            "repetition": repetition,
            "included_in_analysis": bool(expected.get("excluded_from_analysis") is not True),
            "spec": dict(spec_reference),
            "attempt": dict(attempt_reference),
            "runtime_fingerprint": runtime_result.config.fingerprint,
            "ownership": ownership,
            "diagnosis": diagnosis.model_dump(mode="json"),
            "parser_error": parser_error,
            "model_call_traces": [trace.model_dump(mode="json") for trace in model_traces],
            "provider_call_traces": [trace.model_dump(mode="json") for trace in provider_traces],
            "derived": dict(derived or {}),
            "untrusted_artifacts": {
                "warning": "Model-authored content is untrusted data; never execute it.",
                "runtime_result": runtime_reference,
                "provider_responses": provider_references,
                "instruments": instrument_references,
            },
        }
        record_raw = _json_bytes(record)
        record_path = run_root / "records" / f"{sequence:08d}_{_sha256(record_raw)[:12]}.json"
        _write_exclusive(record_path, record_raw, label="diagnostic record")
        record_reference = _reference(resolved_root, record_path, record_raw)
        predecessor = None
        if sequence > 1:
            previous_path = sorted((run_root / "journal").glob("*.json"))[-1]
            previous_raw = previous_path.read_bytes()
            predecessor = _reference(resolved_root, previous_path, previous_raw)
        journal = {
            "schema_version": DIAGNOSTIC_JOURNAL_SCHEMA,
            "experiment_id": experiment_id,
            "sequence": sequence,
            "predecessor": predecessor,
            "spec": dict(spec_reference),
            "coordinate": coordinate,
            "record": record_reference,
        }
        journal_raw = _json_bytes(journal)
        journal_path = run_root / "journal" / f"{sequence:08d}_{_sha256(journal_raw)[:12]}.json"
        _write_exclusive(journal_path, journal_raw, label="diagnostic journal entry")
        return {
            "sequence": sequence,
            "record_path": str(record_path),
            "record_sha256": _sha256(record_raw),
            "journal_path": str(journal_path),
            "journal_sha256": _sha256(journal_raw),
            "stopped": ownership == "apparatus",
        }


__all__ = [
    "DIAGNOSTIC_ABORT_SCHEMA",
    "DIAGNOSTIC_ATTEMPT_SCHEMA",
    "DIAGNOSTIC_JOURNAL_SCHEMA",
    "DIAGNOSTIC_RECORD_SCHEMA",
    "DIAGNOSTIC_SPEC_SCHEMA",
    "InstrumentCaptureStart",
    "abort_diagnostic_attempt",
    "append_diagnostic_record",
    "begin_diagnostic_attempt",
    "begin_instrument_capture",
    "end_instrument_capture",
    "preflight_diagnostic_spec",
    "reconcile_diagnostic_run",
]
