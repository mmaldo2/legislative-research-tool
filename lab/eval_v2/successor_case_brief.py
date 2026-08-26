"""Provider-neutral admission and crash-safe execution for bill case briefs.

The scientific freeze and the exposure ledger deliberately remain separate.  A
run spec pins both, while this adapter owns model-result parsing, failure
ownership, and the append-only outcome journal.  Nothing in this module reads
the product database or performs network I/O during preflight.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from lab.eval_v2.bill_case_brief import (
    EvidenceRecord,
    LegislativeCaseBrief,
    bind_response_schema_to_system_prompt,
    legislative_case_brief_schema_json,
    sha256_file,
)
from lab.eval_v2.bill_case_brief_gold import (
    SCORER_VERSION,
    GoldCase,
    score_case_brief,
)
from lab.eval_v2.bill_case_brief_tools import (
    CASE_BRIEF_TOOL_NAMES,
    CaseToolContext,
    build_case_tools,
    case_tool_registry_attestation,
    execute_case_tool,
    validate_raw_tool_results,
)
from lab.eval_v2.exposure_ledger import (
    audit_exposure_cohort,
    claim_exposure_candidate,
    load_exposure_ledger,
    reconcile_exposure_claims,
)
from src.research_runtime.contracts import (
    DecodingConfig,
    FailureKind,
    ResearchRequest,
    ResearchRunResult,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TraceEventType,
)
from src.research_runtime.runtime import LangGraphResearchRuntime

RUN_SPEC_SCHEMA = "bill-case-brief-run-spec/v1"
SCIENTIFIC_MANIFEST_SCHEMA = "bill-case-brief-scientific-manifest/v1"
OUTCOME_SCHEMA = "bill-case-brief-outcome/v1"
OUTCOME_JOURNAL_SCHEMA = "bill-case-brief-outcome-journal/v1"
CLAIM_ADAPTER = "bill-case-brief/v1"
RESPONSE_MODE = "raw-task-json/v1"
RESUMPTION_SCHEMA = "bill-case-brief-resumption/v2"
LEGACY_RESUMPTION_SCHEMA = "bill-case-brief-resumption/v1"
CONTEXT_CAPACITY_SCHEMA = "bill-case-brief-context-capacity/v1"
CONTEXT_CAPACITY_ESTIMATOR = "utf8-bytes-half-plus-2048/v1"
PROVIDER_EXECUTION_SCHEMA = "provider-execution-attestation/v1"
_PROVIDER_EXECUTION_ENV_KEYS = (
    "LLAMA_ARG_CACHE_RAM",
    "LLAMA_ARG_CTX_CHECKPOINTS",
    "OLLAMA_CONTEXT_LENGTH",
    "OLLAMA_FLASH_ATTENTION",
    "OLLAMA_GO_TEMPLATE",
    "OLLAMA_GPU_OVERHEAD",
    "OLLAMA_KEEP_ALIVE",
    "OLLAMA_KV_CACHE_TYPE",
    "OLLAMA_LLM_LIBRARY",
    "OLLAMA_MAX_LOADED_MODELS",
    "OLLAMA_NUM_PARALLEL",
    "OLLAMA_SCHED_SPREAD",
    "OLLAMA_VULKAN",
)
_CONTEXT_BYTES_PER_TOKEN = 2
_CONTEXT_FIXED_TOKEN_RESERVE = 2048
_LEGACY_CONTEXT_WINDOWS_BY_MODEL_DIGEST = {
    "550876f30d77dca2f215ef5a3c30e0f71fff63f5e8afadca4805c0b483b9b21e": 16384,
}
_LEGACY_PROVIDER_IMPLEMENTATIONS_BY_MODEL_DIGEST = {
    "550876f30d77dca2f215ef5a3c30e0f71fff63f5e8afadca4805c0b483b9b21e": "ollama",
}

_REQUIRED_ARTIFACT_ROLES = frozenset(
    {
        "construction_pool",
        "runtime_inventory",
        "source_snapshot",
        "gold",
        "gold_audit",
        "response_schema",
        "tool_contract",
        "prompt_contract",
        "runtime_profile",
        "scorer_contract",
        "resource_budget",
    }
)


class ResearchRuntime(Protocol):
    async def run(self, request: ResearchRequest) -> ResearchRunResult: ...


RuntimeFactory = Callable[..., ResearchRuntime]


@dataclass(frozen=True, slots=True)
class PreparedCase:
    position: int
    case_id: str
    prompt: str
    context: CaseToolContext
    gold: GoldCase


@dataclass(frozen=True, slots=True)
class PreparedRun:
    repo_root: Path
    spec_path: Path
    spec_sha256: str
    spec: Mapping[str, Any]
    cases: tuple[PreparedCase, ...]
    runtime_config: RuntimeConfig
    max_total_tokens: int
    outcome_root: Path

    @property
    def spec_reference(self) -> dict[str, str]:
        return {
            "path": self.spec_path.relative_to(self.repo_root).as_posix(),
            "sha256": self.spec_sha256,
        }


def _context_window_tokens(config: RuntimeConfig) -> int | None:
    if config.context_window_tokens is not None:
        return config.context_window_tokens
    legacy_context_window = _LEGACY_CONTEXT_WINDOWS_BY_MODEL_DIGEST.get(config.model_digest or "")
    if legacy_context_window is not None:
        return legacy_context_window
    if config.provider == "local_openai_compatible":
        raise ValueError("local runtime must pin context_window_tokens")
    return None


def _provider_implementation(config: RuntimeConfig) -> str:
    if config.provider_implementation is not None:
        return config.provider_implementation
    legacy_implementation = _LEGACY_PROVIDER_IMPLEMENTATIONS_BY_MODEL_DIGEST.get(
        config.model_digest or ""
    )
    if legacy_implementation is not None:
        return legacy_implementation
    if config.provider == "local_openai_compatible":
        raise ValueError("local runtime must pin provider_implementation")
    return config.provider


def _case_context_capacity_tokens(
    case: PreparedCase,
    config: RuntimeConfig,
    *,
    registry_bytes: int,
) -> int:
    payload_bytes = len(config.system_prompt.encode("utf-8"))
    payload_bytes += len(case.prompt.encode("utf-8"))
    payload_bytes += registry_bytes
    arguments = {
        "bill_id": case.context.bill_id,
        "cutoff": case.context.cutoff.isoformat(),
    }
    for tool_name in CASE_BRIEF_TOOL_NAMES:
        observation = execute_case_tool(case.context, tool_name, arguments)
        payload_bytes += len(observation.model_dump_json().encode("utf-8"))
    return math.ceil(payload_bytes / _CONTEXT_BYTES_PER_TOKEN) + _CONTEXT_FIXED_TOKEN_RESERVE


def _context_capacity_attestation(
    cases: Sequence[PreparedCase],
    config: RuntimeConfig,
) -> dict[str, Any] | None:
    context_window_tokens = _context_window_tokens(config)
    if context_window_tokens is None:
        return None
    registry_bytes = 0
    if cases:
        registry = case_tool_registry_attestation(cases[0].context)
        registry_bytes = len(
            json.dumps(
                registry["tools"],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode("utf-8")
        )
    estimates = [
        {
            "case_id": case.case_id,
            "estimated_context_tokens": _case_context_capacity_tokens(
                case,
                config,
                registry_bytes=registry_bytes,
            ),
        }
        for case in cases
    ]
    oversized = [
        row for row in estimates if row["estimated_context_tokens"] > context_window_tokens
    ]
    if oversized:
        first = oversized[0]
        raise ValueError(
            "context capacity preflight rejected "
            f"{first['case_id']}: estimated {first['estimated_context_tokens']} tokens "
            f"> pinned {context_window_tokens}"
        )
    payload: dict[str, Any] = {
        "schema_version": CONTEXT_CAPACITY_SCHEMA,
        "estimator": CONTEXT_CAPACITY_ESTIMATOR,
        "model": config.model,
        "model_digest": config.model_digest,
        "context_window_tokens": context_window_tokens,
        "case_ids": [case.case_id for case in cases],
        "estimates": estimates,
        "max_estimated_context_tokens": max(
            (row["estimated_context_tokens"] for row in estimates),
            default=0,
        ),
    }
    payload["attestation_sha256"] = _sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    return payload


def _provider_execution_attestation(config: RuntimeConfig) -> dict[str, Any]:
    implementation_name = _provider_implementation(config)
    settings: dict[str, str | None] = {}
    implementation = {"name": implementation_name, "version": None}
    if implementation_name == "ollama":
        settings = {key: os.environ.get(key) for key in _PROVIDER_EXECUTION_ENV_KEYS}
        implementation = {"name": "ollama", "version": _ollama_version()}
    payload: dict[str, Any] = {
        "schema_version": PROVIDER_EXECUTION_SCHEMA,
        "provider": config.provider,
        "endpoint": config.endpoint,
        "model": config.model,
        "model_digest": config.model_digest,
        "context_window_tokens": _context_window_tokens(config),
        "implementation": implementation,
        "settings": settings,
    }
    payload["attestation_sha256"] = _sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    return payload


def _ollama_version() -> str:
    completed = subprocess.run(
        ["ollama", "--version"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    prefix = "ollama version is "
    output = completed.stdout.strip()
    if completed.returncode != 0 or not output.startswith(prefix):
        raise ValueError("unable to attest the local Ollama provider version")
    version = output.removeprefix(prefix).strip()
    if not version:
        raise ValueError("unable to attest the local Ollama provider version")
    return version


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _valid_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _repo_path(repo_root: Path, value: object, *, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} path must be a non-empty repository-relative string")
    relative = Path(value)
    if relative.is_absolute():
        raise ValueError(f"{label} path must be repository-relative")
    root = repo_root.resolve()
    path = (root / relative).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError(f"{label} path escapes repository")
    return path


def _read_reference(
    reference: object,
    *,
    repo_root: Path,
    label: str,
) -> tuple[Path, str, dict[str, Any]]:
    if not isinstance(reference, Mapping):
        raise ValueError(f"{label} reference must be an object")
    path = _repo_path(repo_root, reference.get("path"), label=label)
    expected = reference.get("sha256")
    if not _valid_sha256(expected):
        raise ValueError(f"{label} sha256 must be lowercase hexadecimal")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{label} is unavailable: {path}") from exc
    observed = _sha256(raw)
    if observed != expected:
        raise ValueError(f"{label} digest mismatch: expected {expected}, observed {observed}")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is not valid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return path, observed, payload


def _case_rows(payload: Mapping[str, Any], *, label: str) -> tuple[Mapping[str, Any], ...]:
    raw = payload.get("cases")
    if not isinstance(raw, list) or any(not isinstance(item, Mapping) for item in raw):
        raise ValueError(f"{label} cases must be a list of objects")
    rows = tuple(raw)
    ids = [item.get("case_id") for item in rows]
    if any(not isinstance(item, str) or not item for item in ids):
        raise ValueError(f"{label} case IDs must be non-empty strings")
    if len(ids) != len(set(ids)):
        raise ValueError(f"{label} case IDs must be unique")
    return rows


def _index_cases(payload: Mapping[str, Any], *, label: str) -> dict[str, Mapping[str, Any]]:
    return {str(item["case_id"]): item for item in _case_rows(payload, label=label)}


def _manifest_artifacts(
    manifest: Mapping[str, Any], *, repo_root: Path
) -> dict[str, Mapping[str, Any]]:
    if manifest.get("schema_version") != SCIENTIFIC_MANIFEST_SCHEMA:
        raise ValueError("unsupported case-brief scientific manifest schema")
    raw_artifacts = manifest.get("artifacts")
    if not isinstance(raw_artifacts, Mapping):
        raise ValueError("scientific manifest artifacts must be an object")
    missing = sorted(_REQUIRED_ARTIFACT_ROLES - set(raw_artifacts))
    if missing:
        raise ValueError(f"scientific manifest lacks required artifacts: {missing}")
    loaded: dict[str, Mapping[str, Any]] = {}
    paths: set[Path] = set()
    for role, reference in raw_artifacts.items():
        if not isinstance(role, str) or not role:
            raise ValueError("scientific artifact role must be non-empty")
        path, _, payload = _read_reference(
            reference,
            repo_root=repo_root,
            label=f"scientific artifact {role}",
        )
        if path in paths:
            raise ValueError("scientific artifact paths must be unique")
        paths.add(path)
        loaded[role] = payload
    return loaded


def _assert_response_contract(payload: Mapping[str, Any]) -> None:
    observed = payload.get("json_schema", payload.get("response_schema", payload))
    if observed != LegislativeCaseBrief.model_json_schema():
        raise ValueError("frozen response schema differs from LegislativeCaseBrief")


def _runtime_config(
    spec: Mapping[str, Any],
    artifacts: Mapping[str, Mapping[str, Any]],
) -> tuple[RuntimeConfig, int]:
    raw_runtime = spec.get("runtime")
    if not isinstance(raw_runtime, Mapping):
        raise ValueError("run spec runtime must be an object")
    for field in ("model", "provider"):
        if not isinstance(raw_runtime.get(field), str) or not raw_runtime[field]:
            raise ValueError(f"run spec runtime {field} must be a non-empty string")
    if not _valid_sha256(raw_runtime.get("model_digest")):
        raise ValueError("run spec runtime must pin the model artifact digest")
    profile = artifacts["runtime_profile"]
    if profile.get("arm") != RuntimeArm.BARE.value:
        raise ValueError("case-brief runtime profile must use the bare arm")
    if tuple(profile.get("tool_names", ())) != CASE_BRIEF_TOOL_NAMES:
        raise ValueError("runtime profile differs from the exact three case-brief tools")
    if profile.get("response_mode") != RESPONSE_MODE:
        raise ValueError("runtime profile must use raw task-level JSON parsing")

    prompt_contract = artifacts["prompt_contract"]
    if prompt_contract.get("schema_version") != "bill-case-brief-prompt-contract/v2":
        raise ValueError("unsupported prompt contract schema")
    base_system_prompt = prompt_contract.get("base_system_prompt")
    system_prompt = prompt_contract.get("system_prompt")
    if not isinstance(base_system_prompt, str) or not isinstance(system_prompt, str):
        raise ValueError("prompt contract lacks its system prompt components")
    expected_system_prompt = bind_response_schema_to_system_prompt(base_system_prompt)
    if system_prompt != expected_system_prompt:
        raise ValueError("prompt contract does not expose the exact response schema")
    expected_schema_digest = _sha256(legislative_case_brief_schema_json().encode("utf-8"))
    if prompt_contract.get("response_schema_sha256") != expected_schema_digest:
        raise ValueError("prompt contract response schema digest mismatch")
    decoding = DecodingConfig.model_validate(raw_runtime.get("decoding"))
    budget = artifacts["resource_budget"]
    max_model_calls = budget.get("max_model_calls")
    max_total_tokens = budget.get("max_total_tokens")
    timeout_seconds = budget.get("timeout_seconds")
    if (
        not isinstance(max_model_calls, int)
        or isinstance(max_model_calls, bool)
        or max_model_calls < 1
        or not isinstance(max_total_tokens, int)
        or isinstance(max_total_tokens, bool)
        or max_total_tokens < 1
        or not isinstance(timeout_seconds, (int, float))
        or isinstance(timeout_seconds, bool)
        or timeout_seconds <= 0
    ):
        raise ValueError("resource budget contract is incomplete")
    for name, expected in (
        ("max_model_calls", max_model_calls),
        ("max_total_tokens", max_total_tokens),
        ("timeout_seconds", timeout_seconds),
    ):
        if raw_runtime.get(name) != expected:
            raise ValueError(f"run spec runtime {name} differs from the frozen budget")
    config = RuntimeConfig(
        arm=RuntimeArm(str(raw_runtime.get("arm"))),
        model=str(raw_runtime["model"]),
        provider=str(raw_runtime["provider"]),
        provider_implementation=raw_runtime.get("provider_implementation"),
        endpoint=(str(raw_runtime["endpoint"]) if raw_runtime.get("endpoint") else None),
        model_digest=raw_runtime.get("model_digest"),
        tool_names=tuple(str(name) for name in raw_runtime.get("tool_names", ())),
        system_prompt=system_prompt,
        decoding=decoding,
        max_model_calls=max_model_calls,
        max_total_tokens=max_total_tokens,
        context_window_tokens=raw_runtime.get("context_window_tokens"),
        timeout_seconds=float(timeout_seconds),
    )
    if config.arm is not RuntimeArm.BARE or config.tool_names != CASE_BRIEF_TOOL_NAMES:
        raise ValueError("run spec must bind the bare arm and exact three tools")
    if raw_runtime.get("fingerprint") != config.fingerprint:
        raise ValueError("run spec runtime fingerprint mismatch")
    return config, max_total_tokens


def _source_records(row: Mapping[str, Any]) -> tuple[EvidenceRecord, ...]:
    raw_records = row.get("records")
    if not isinstance(raw_records, list):
        raise ValueError("source case records must be a list")
    return tuple(EvidenceRecord.from_dict(item) for item in raw_records)


def _gold_case(row: Mapping[str, Any]) -> GoldCase:
    raw = row.get("gold_case", row)
    return GoldCase.model_validate(raw)


def _prompt_for_case(case: Mapping[str, Any], prompt_contract: Mapping[str, Any]) -> str:
    explicit = case.get("prompt")
    if isinstance(explicit, str) and explicit:
        return explicit
    template = prompt_contract.get("user_prompt_template")
    if not isinstance(template, str) or not template:
        raise ValueError("case and prompt contract do not provide a user prompt")
    try:
        return template.format_map({key: str(value) for key, value in case.items()})
    except (KeyError, ValueError) as exc:
        raise ValueError("case prompt cannot be rendered from the frozen template") from exc


def _assert_exposure_binding(
    *,
    spec: Mapping[str, Any],
    manifest_sha256: str,
    case_ids: Sequence[str],
    repo_root: Path,
    require_all_sealed: bool,
) -> None:
    reference = spec.get("exposure_ledger")
    if not isinstance(reference, Mapping):
        raise ValueError("run spec lacks an exposure ledger reference")
    ledger = load_exposure_ledger(reference, repo_root=repo_root)
    if tuple(case_ids) != ledger.candidate_universe_ids:
        raise ValueError("run spec cases differ from the exposure universe order")
    root_payload = json.loads(ledger.chain[0].read_bytes())
    if root_payload.get("claim_adapter") != CLAIM_ADAPTER:
        raise ValueError("exposure genesis uses the wrong claim adapter")
    if root_payload.get("scientific_manifest_sha256") != manifest_sha256:
        raise ValueError("exposure genesis differs from the scientific manifest")
    audit = audit_exposure_cohort(
        reference,
        case_ids,
        repo_root=repo_root,
        require_current_head=True,
    )
    if require_all_sealed and not audit["valid"]:
        raise ValueError(f"provider-free preflight requires a sealed cohort: {audit['reasons']}")
    allowed_resume_reasons = {
        "candidate_already_exposed",
        "cohort_differs_from_exact_remaining_set",
    }
    if not audit["valid"] and not set(audit["reasons"]).issubset(allowed_resume_reasons):
        raise ValueError(f"exposure preflight failed: {audit['reasons']}")


def preflight_run_spec(
    spec_path: Path,
    *,
    repo_root: Path,
    require_all_sealed: bool = True,
) -> PreparedRun:
    """Admit one digest-complete run without constructing a provider client."""

    root = repo_root.resolve()
    path = spec_path.resolve()
    if not path.is_relative_to(root):
        raise ValueError("run spec must live inside the repository")
    raw = path.read_bytes()
    spec_sha256 = _sha256(raw)
    spec = json.loads(raw)
    if not isinstance(spec, dict) or spec.get("schema_version") != RUN_SPEC_SCHEMA:
        raise ValueError("unsupported case-brief run spec schema")
    if spec.get("claim_adapter") != CLAIM_ADAPTER:
        raise ValueError("run spec uses the wrong claim adapter")
    run_id = spec.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run spec requires a non-empty run_id")
    _, manifest_sha256, manifest = _read_reference(
        spec.get("scientific_manifest"),
        repo_root=root,
        label="scientific manifest",
    )
    if spec.get("scientific_manifest_sha256") != manifest_sha256:
        raise ValueError("run spec scientific digest differs from its manifest reference")
    artifacts = _manifest_artifacts(manifest, repo_root=root)
    _assert_response_contract(artifacts["response_schema"])
    if artifacts["scorer_contract"].get("scorer_version") != SCORER_VERSION:
        raise ValueError("frozen scorer contract differs from the installed scorer")
    if artifacts["gold_audit"].get("valid") is not True:
        raise ValueError("independent gold audit is not valid")

    runtime_config, max_total_tokens = _runtime_config(spec, artifacts)
    spec_cases = _case_rows(spec, label="run spec")
    expected_case_count = spec.get("expected_case_count")
    if (
        not isinstance(expected_case_count, int)
        or isinstance(expected_case_count, bool)
        or expected_case_count < 1
        or expected_case_count != len(spec_cases)
    ):
        raise ValueError("run spec expected_case_count differs from its cases")
    inventory_cases = _case_rows(artifacts["runtime_inventory"], label="runtime inventory")
    spec_ids = tuple(str(item["case_id"]) for item in spec_cases)
    if manifest.get("case_ids") != list(spec_ids):
        raise ValueError("scientific manifest case order differs from the run spec")
    if spec_ids != tuple(str(item["case_id"]) for item in inventory_cases):
        raise ValueError("run spec order differs from the frozen runtime inventory")
    source_index = _index_cases(artifacts["source_snapshot"], label="source snapshot")
    gold_index = _index_cases(artifacts["gold"], label="gold")
    if set(spec_ids) != set(source_index) or set(spec_ids) != set(gold_index):
        raise ValueError("source or gold cases differ from the run inventory")

    tool_contract = artifacts["tool_contract"]
    expected_registry = tool_contract.get("effective_registry")
    if not isinstance(expected_registry, Mapping):
        raise ValueError("tool contract lacks an effective registry attestation")
    prepared_cases: list[PreparedCase] = []
    for expected_position, case in enumerate(spec_cases, start=1):
        position = case.get("position", expected_position)
        if position != expected_position:
            raise ValueError("run spec cases are not in canonical position order")
        case_id = str(case["case_id"])
        inventory = inventory_cases[expected_position - 1]
        for field in (
            "bill_id",
            "jurisdiction_id",
            "session_id",
            "identifier",
            "cutoff",
        ):
            if case.get(field) != inventory.get(field):
                raise ValueError(f"run spec case {case_id} differs from inventory field {field}")
        source_row = source_index[case_id]
        records = _source_records(source_row)
        source_digest = source_row.get("source_digest")
        if not _valid_sha256(source_digest):
            raise ValueError(f"source case {case_id} lacks a source digest")
        context = CaseToolContext(
            case_id=case_id,
            bill_id=str(case["bill_id"]),
            cutoff=date.fromisoformat(str(case["cutoff"])),
            source_digest=str(source_digest),
            records=records,
        )
        if case_tool_registry_attestation(context) != expected_registry:
            raise ValueError("effective bound tool registry differs from the frozen contract")
        gold = _gold_case(gold_index[case_id])
        if (
            gold.case_id != case_id
            or gold.bill_id != context.bill_id
            or gold.cutoff != context.cutoff
            or gold.jurisdiction_id != case["jurisdiction_id"]
            or gold.session_id != case["session_id"]
            or gold.identifier != case["identifier"]
        ):
            raise ValueError(f"gold scope differs from frozen case {case_id}")
        prepared_cases.append(
            PreparedCase(
                position=expected_position,
                case_id=case_id,
                prompt=_prompt_for_case(case, artifacts["prompt_contract"]),
                context=context,
                gold=gold,
            )
        )

    _assert_exposure_binding(
        spec=spec,
        manifest_sha256=manifest_sha256,
        case_ids=spec_ids,
        repo_root=root,
        require_all_sealed=require_all_sealed,
    )
    outcome_root = _repo_path(root, spec.get("outcome_root"), label="outcome_root")
    prepared = PreparedRun(
        repo_root=root,
        spec_path=path,
        spec_sha256=spec_sha256,
        spec=spec,
        cases=tuple(prepared_cases),
        runtime_config=runtime_config,
        max_total_tokens=max_total_tokens,
        outcome_root=outcome_root,
    )
    if require_all_sealed:
        _context_capacity_attestation(prepared.cases, prepared.runtime_config)
    return prepared


def _write_exclusive(path: Path, payload: Mapping[str, Any], *, label: str) -> dict[str, str]:
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        raise ValueError(f"{label} already exists") from exc
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    return {"path": path.as_posix(), "sha256": _sha256(raw)}


@contextmanager
def _outcome_lock(path: Path):  # type: ignore[no-untyped-def]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            if stream.tell() == stream.seek(0, os.SEEK_END):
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


def _claim_map(prepared: PreparedRun) -> dict[str, Mapping[str, Any]]:
    audit = audit_exposure_cohort(
        prepared.spec["exposure_ledger"],
        [case.case_id for case in prepared.cases],
        repo_root=prepared.repo_root,
        require_current_head=True,
    )
    claims: dict[str, Mapping[str, Any]] = {}
    for reference in audit.get("write_ahead_claims", ()):
        path, digest, payload = _read_reference(
            reference,
            repo_root=prepared.repo_root,
            label="case exposure claim",
        )
        case_id = payload.get("candidate_id")
        if not isinstance(case_id, str) or case_id in claims:
            raise ValueError("exposure claims have invalid or duplicate case identity")
        if (
            payload.get("run_id") != prepared.spec["run_id"]
            or payload.get("spec_snapshot") != prepared.spec_reference
        ):
            raise ValueError("exposure claim belongs to another run or spec snapshot")
        claims[case_id] = {
            **payload,
            "path": path.relative_to(prepared.repo_root).as_posix(),
            "sha256": digest,
        }
    return claims


def _outcome_filename(case_id: str) -> str:
    return hashlib.sha256(case_id.encode()).hexdigest() + ".json"


def _load_outcomes(prepared: PreparedRun) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    cases_dir = prepared.outcome_root / "cases"
    journals_dir = prepared.outcome_root / "journal"
    outcomes: dict[str, dict[str, Any]] = {}
    references: dict[str, dict[str, str]] = {}
    for path in sorted(cases_dir.glob("*.json")) if cases_dir.exists() else ():
        raw = path.read_bytes()
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("schema_version") != OUTCOME_SCHEMA:
            raise ValueError("outcome artifact has an unsupported schema")
        case_id = payload.get("case_id")
        if not isinstance(case_id, str) or case_id in outcomes:
            raise ValueError("duplicate outcome for case")
        outcomes[case_id] = payload
        references[case_id] = {
            "path": path.relative_to(prepared.repo_root).as_posix(),
            "sha256": _sha256(raw),
        }
    journal: list[dict[str, Any]] = []
    predecessor: Mapping[str, Any] | None = None
    for sequence, path in enumerate(sorted(journals_dir.glob("*.json")), start=1):
        raw = path.read_bytes()
        payload = json.loads(raw)
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != OUTCOME_JOURNAL_SCHEMA
            or payload.get("sequence") != sequence
            or payload.get("predecessor") != predecessor
        ):
            raise ValueError("outcome journal is not an append-only predecessor chain")
        case_id = payload.get("case_id")
        if case_id not in outcomes or payload.get("outcome") != references[case_id]:
            raise ValueError("outcome journal does not bind its immutable outcome")
        journal.append(payload)
        predecessor = {
            "path": path.relative_to(prepared.repo_root).as_posix(),
            "sha256": _sha256(raw),
        }
    return outcomes, journal


def _artifact_reference(prepared: PreparedRun, path: Path) -> dict[str, str]:
    return {
        "path": path.relative_to(prepared.repo_root).as_posix(),
        "sha256": sha256_file(path),
    }


def _validate_capacity_attestation(
    prepared: PreparedRun,
    payload: object,
    *,
    expected_case_ids: Sequence[str],
) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError("resumption lacks a context capacity attestation")
    by_case_id = {case.case_id: case for case in prepared.cases}
    expected_cases = tuple(by_case_id[case_id] for case_id in expected_case_ids)
    expected = _context_capacity_attestation(
        expected_cases,
        prepared.runtime_config,
    )
    if expected is None or dict(payload) != expected:
        raise ValueError("resumption context capacity attestation differs from the run")


def _validate_provider_execution_attestation(
    prepared: PreparedRun,
    payload: object,
) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError("resumption lacks a provider execution attestation")
    settings = payload.get("settings")
    implementation = payload.get("implementation")
    if not isinstance(settings, Mapping) or not isinstance(implementation, Mapping):
        raise ValueError("resumption provider execution attestation is invalid")
    implementation_name = _provider_implementation(prepared.runtime_config)
    expected_setting_keys = (
        set(_PROVIDER_EXECUTION_ENV_KEYS) if implementation_name == "ollama" else set()
    )
    if set(settings) != expected_setting_keys or any(
        value is not None and not isinstance(value, str) for value in settings.values()
    ):
        raise ValueError("resumption provider execution attestation is invalid")
    version = implementation.get("version")
    if (
        set(implementation) != {"name", "version"}
        or implementation.get("name") != implementation_name
        or (implementation_name == "ollama" and (not isinstance(version, str) or not version))
        or (implementation_name != "ollama" and version is not None)
    ):
        raise ValueError("resumption provider execution attestation is invalid")
    unsigned = dict(payload)
    digest = unsigned.pop("attestation_sha256", None)
    expected_digest = _sha256(
        json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    if (
        payload.get("schema_version") != PROVIDER_EXECUTION_SCHEMA
        or payload.get("provider") != prepared.runtime_config.provider
        or payload.get("endpoint") != prepared.runtime_config.endpoint
        or payload.get("model") != prepared.runtime_config.model
        or payload.get("model_digest") != prepared.runtime_config.model_digest
        or payload.get("context_window_tokens") != _context_window_tokens(prepared.runtime_config)
        or digest != expected_digest
    ):
        raise ValueError("resumption provider execution attestation differs from the run")


def _assert_provider_execution_matches(
    config: RuntimeConfig,
    expected: Mapping[str, Any],
) -> None:
    if _provider_execution_attestation(config) != dict(expected):
        raise ValueError("active provider execution settings changed after resumption")


def _load_resumptions(
    prepared: PreparedRun,
    outcomes: Mapping[str, Mapping[str, Any]],
    journal: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    paths = sorted((prepared.outcome_root / "resumptions").glob("*.json"))
    if not paths:
        return []
    case_ids = [case.case_id for case in prepared.cases]
    journal_paths = sorted((prepared.outcome_root / "journal").glob("*.json"))
    if len(journal_paths) != len(journal):
        raise ValueError("outcome journal file population changed during reconciliation")
    journal_refs = [_artifact_reference(prepared, path) for path in journal_paths]
    resumptions: list[dict[str, Any]] = []
    predecessor: Mapping[str, Any] | None = None
    seen_apparatus_cases: set[str] = set()
    for sequence, path in enumerate(paths, start=1):
        raw = path.read_bytes()
        payload = json.loads(raw)
        schema_version = payload.get("schema_version") if isinstance(payload, dict) else None
        if (
            not isinstance(payload, dict)
            or schema_version not in {LEGACY_RESUMPTION_SCHEMA, RESUMPTION_SCHEMA}
            or payload.get("sequence") != sequence
            or payload.get("predecessor") != predecessor
            or payload.get("run_id") != prepared.spec["run_id"]
            or payload.get("spec_snapshot") != prepared.spec_reference
        ):
            raise ValueError("resumption journal is invalid")
        apparatus_case_id = payload.get("apparatus_case_id")
        if (
            not isinstance(apparatus_case_id, str)
            or apparatus_case_id in seen_apparatus_cases
            or apparatus_case_id not in outcomes
            or outcomes[apparatus_case_id].get("ownership") != "apparatus"
        ):
            raise ValueError("resumption does not identify one unresumed apparatus outcome")
        position = case_ids.index(apparatus_case_id)
        if position + 1 >= len(case_ids):
            raise ValueError("resumption cannot follow the final case")
        outcome_journal_position = next(
            (
                index
                for index, item in enumerate(journal)
                if item.get("case_id") == apparatus_case_id
            ),
            None,
        )
        if (
            outcome_journal_position is None
            or payload.get("outcome_journal_head") != journal_refs[outcome_journal_position]
        ):
            raise ValueError("resumption is not bound to its apparatus outcome journal head")
        remaining_case_ids = case_ids[position + 1 :]
        if payload.get("resume_from_case_id") != remaining_case_ids[0]:
            raise ValueError("resumption does not begin at the next canonical case")
        _validate_capacity_attestation(
            prepared,
            payload.get("capacity_attestation"),
            expected_case_ids=remaining_case_ids,
        )
        if schema_version == RESUMPTION_SCHEMA:
            _validate_provider_execution_attestation(
                prepared,
                payload.get("provider_execution_attestation"),
            )
        seen_apparatus_cases.add(apparatus_case_id)
        resumptions.append(payload)
        predecessor = {
            "path": path.relative_to(prepared.repo_root).as_posix(),
            "sha256": _sha256(raw),
        }
    return resumptions


def _append_resumption(
    prepared: PreparedRun,
    state: Mapping[str, Any],
    capacity_attestation: Mapping[str, Any],
) -> dict[str, str]:
    apparatus_case_id = state.get("blocking_apparatus_case_id")
    still_sealed = state.get("still_sealed")
    if not state.get("stopped") or not isinstance(apparatus_case_id, str):
        raise ValueError("run does not have an apparatus-owned stop to resume")
    if not isinstance(still_sealed, list) or not still_sealed:
        raise ValueError("run has no sealed case after its apparatus-owned stop")
    provider_execution_attestation = _provider_execution_attestation(prepared.runtime_config)
    with _outcome_lock(prepared.outcome_root / ".outcome.lock"):
        _claim_map(prepared)
        outcomes, journal = _load_outcomes(prepared)
        resumptions = _load_resumptions(prepared, outcomes, journal)
        if any(item["apparatus_case_id"] == apparatus_case_id for item in resumptions):
            raise ValueError("apparatus outcome already has a resumption authorization")
        journal_paths = sorted((prepared.outcome_root / "journal").glob("*.json"))
        apparatus_journal_position = next(
            index for index, item in enumerate(journal) if item.get("case_id") == apparatus_case_id
        )
        predecessor = None
        if resumptions:
            previous_path = sorted((prepared.outcome_root / "resumptions").glob("*.json"))[-1]
            predecessor = _artifact_reference(prepared, previous_path)
        payload = {
            "schema_version": RESUMPTION_SCHEMA,
            "run_id": prepared.spec["run_id"],
            "spec_snapshot": prepared.spec_reference,
            "sequence": len(resumptions) + 1,
            "predecessor": predecessor,
            "apparatus_case_id": apparatus_case_id,
            "outcome_journal_head": _artifact_reference(
                prepared,
                journal_paths[apparatus_journal_position],
            ),
            "resume_from_case_id": still_sealed[0],
            "capacity_attestation": dict(capacity_attestation),
            "provider_execution_attestation": provider_execution_attestation,
            "reason": "operator-confirmed isolated apparatus failure after capacity revalidation",
        }
        path = (
            prepared.outcome_root
            / "resumptions"
            / (f"{len(resumptions) + 1:08d}_{_sha256(apparatus_case_id.encode())[:12]}.json")
        )
        absolute = _write_exclusive(path, payload, label="resumption authorization")
        return {
            "path": path.relative_to(prepared.repo_root).as_posix(),
            "sha256": absolute["sha256"],
        }


def _assert_active_provider_execution(prepared: PreparedRun) -> None:
    with _outcome_lock(prepared.outcome_root / ".outcome.lock"):
        outcomes, journal = _load_outcomes(prepared)
        resumptions = _load_resumptions(prepared, outcomes, journal)
        latest = resumptions[-1] if resumptions else None
    if latest is None or latest.get("schema_version") != RESUMPTION_SCHEMA:
        return
    expected = latest.get("provider_execution_attestation")
    if not isinstance(expected, Mapping):
        raise ValueError("active resumption lacks a provider execution attestation")
    _assert_provider_execution_matches(prepared.runtime_config, expected)


def _validate_outcome(
    prepared: PreparedRun,
    payload: Mapping[str, Any],
    claims: Mapping[str, Mapping[str, Any]],
) -> None:
    case_id = payload.get("case_id")
    claim = claims.get(str(case_id))
    if claim is None:
        raise ValueError("orphan outcome has no canonical exposure claim")
    if (
        payload.get("run_id") != prepared.spec["run_id"]
        or payload.get("scientific_manifest_sha256") != prepared.spec["scientific_manifest_sha256"]
        or payload.get("spec_snapshot") != prepared.spec_reference
        or payload.get("claim") != {"path": claim["path"], "sha256": claim["sha256"]}
    ):
        raise ValueError("outcome disagrees with claim, run spec, or scientific freeze")
    ownership = payload.get("ownership")
    if ownership not in {"model", "apparatus"}:
        raise ValueError("outcome has invalid ownership")
    if ownership == "apparatus" and payload.get("scores") is not None:
        raise ValueError("apparatus outcomes cannot carry scientific scores")


def _append_journal_for_outcome(
    prepared: PreparedRun,
    *,
    case_id: str,
    outcome_reference: Mapping[str, str],
    journal: Sequence[Mapping[str, Any]],
) -> dict[str, str]:
    sequence = len(journal) + 1
    predecessor = None
    if journal:
        previous_path = sorted((prepared.outcome_root / "journal").glob("*.json"))[-1]
        previous_raw = previous_path.read_bytes()
        predecessor = {
            "path": previous_path.relative_to(prepared.repo_root).as_posix(),
            "sha256": _sha256(previous_raw),
        }
    payload = {
        "schema_version": OUTCOME_JOURNAL_SCHEMA,
        "run_id": prepared.spec["run_id"],
        "sequence": sequence,
        "predecessor": predecessor,
        "case_id": case_id,
        "outcome": dict(outcome_reference),
    }
    path = (
        prepared.outcome_root
        / "journal"
        / (f"{sequence:08d}_{outcome_reference['sha256'][:12]}.json")
    )
    reference = _write_exclusive(path, payload, label="outcome journal entry")
    return {
        "path": Path(reference["path"]).relative_to(prepared.repo_root).as_posix(),
        "sha256": reference["sha256"],
    }


def reconcile_run(prepared: PreparedRun) -> dict[str, Any]:
    """Reconcile claims/outcomes and derive state without reinvoking any case."""

    reconcile_exposure_claims(prepared.spec["exposure_ledger"], repo_root=prepared.repo_root)
    with _outcome_lock(prepared.outcome_root / ".outcome.lock"):
        claims = _claim_map(prepared)
        outcomes, journal = _load_outcomes(prepared)
        for payload in outcomes.values():
            _validate_outcome(prepared, payload, claims)
        journaled = {str(item["case_id"]) for item in journal}
        orphans = [case_id for case_id in outcomes if case_id not in journaled]
        if len(orphans) > 1:
            raise ValueError("multiple orphan outcomes require operator intervention")
        if orphans:
            case_id = orphans[0]
            path = prepared.outcome_root / "cases" / _outcome_filename(case_id)
            _append_journal_for_outcome(
                prepared,
                case_id=case_id,
                outcome_reference={
                    "path": path.relative_to(prepared.repo_root).as_posix(),
                    "sha256": _sha256(path.read_bytes()),
                },
                journal=journal,
            )
            outcomes, journal = _load_outcomes(prepared)

        case_ids = [case.case_id for case in prepared.cases]
        submitted = [case_id for case_id in case_ids if case_id in claims]
        if submitted != case_ids[: len(submitted)]:
            raise ValueError("exposure claims are not a canonical case prefix")
        outcome_order = [str(item["case_id"]) for item in journal]
        if outcome_order != sorted(outcome_order, key=case_ids.index):
            raise ValueError("outcomes are not in canonical case order")
        resumptions = _load_resumptions(prepared, outcomes, journal)
        resumed_apparatus_cases = {str(item["apparatus_case_id"]) for item in resumptions}
        apparatus_positions = sorted(
            case_ids.index(case_id)
            for case_id, outcome in outcomes.items()
            if outcome.get("ownership") == "apparatus"
        )
        for apparatus_position in apparatus_positions:
            apparatus_case_id = case_ids[apparatus_position]
            if (
                len(submitted) > apparatus_position + 1
                and apparatus_case_id not in resumed_apparatus_cases
            ):
                raise ValueError("a case was claimed after an unauthorized apparatus-owned stop")
        completed = [
            case_id
            for case_id in submitted
            if case_id in outcomes and outcomes[case_id].get("completion_recovered") is True
        ]
        scored = [
            case_id
            for case_id in submitted
            if case_id in outcomes and outcomes[case_id].get("scores") is not None
        ]
        sealed = case_ids[len(submitted) :]
        blocking_apparatus_case_id = next(
            (
                case_ids[position]
                for position in reversed(apparatus_positions)
                if case_ids[position] not in resumed_apparatus_cases
                and position + 1 < len(case_ids)
            ),
            None,
        )
        return {
            "schema_version": "bill-case-brief-run-state/v1",
            "run_id": prepared.spec["run_id"],
            "selected": case_ids,
            "submitted": submitted,
            "completed": completed,
            "scored": scored,
            "exposed_unresolved": [case_id for case_id in submitted if case_id not in outcomes],
            "still_sealed": sealed,
            "outcome_count": len(outcomes),
            "journal_count": len(journal),
            "apparatus_outcomes": [case_ids[position] for position in apparatus_positions],
            "resumption_count": len(resumptions),
            "blocking_apparatus_case_id": blocking_apparatus_case_id,
            "stopped": blocking_apparatus_case_id is not None,
        }


def write_outcome(
    prepared: PreparedRun,
    *,
    case: PreparedCase,
    claim: Mapping[str, str],
    ownership: str,
    outcome_kind: str,
    completion_recovered: bool,
    raw_completion: str | None,
    runtime_result: ResearchRunResult,
    observations: Sequence[Mapping[str, Any]] = (),
    brief: Mapping[str, Any] | None = None,
    scores: Mapping[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, str]:
    """Persist one immutable outcome and append it to the write-exclusive journal."""

    payload = {
        "schema_version": OUTCOME_SCHEMA,
        "run_id": prepared.spec["run_id"],
        "case_id": case.case_id,
        "position": case.position,
        "scientific_manifest_sha256": prepared.spec["scientific_manifest_sha256"],
        "spec_snapshot": prepared.spec_reference,
        "claim": {"path": claim["path"], "sha256": claim["sha256"]},
        "ownership": ownership,
        "outcome_kind": outcome_kind,
        "completion_recovered": completion_recovered,
        "raw_completion": raw_completion,
        "runtime_result": runtime_result.model_dump(mode="json"),
        "observations": list(observations),
        "brief": brief,
        "scores": scores,
        "error": error,
    }
    with _outcome_lock(prepared.outcome_root / ".outcome.lock"):
        claims = _claim_map(prepared)
        expected = claims.get(case.case_id)
        if expected is None or any(
            expected.get(key) != claim.get(key) for key in ("path", "sha256")
        ):
            raise ValueError("outcome claim is not the canonical case claim")
        outcomes, journal = _load_outcomes(prepared)
        if case.case_id in outcomes:
            raise ValueError("duplicate outcome for case")
        _validate_outcome(prepared, payload, claims)
        path = prepared.outcome_root / "cases" / _outcome_filename(case.case_id)
        absolute_reference = _write_exclusive(path, payload, label="case outcome")
        reference = {
            "path": path.relative_to(prepared.repo_root).as_posix(),
            "sha256": absolute_reference["sha256"],
        }
        _append_journal_for_outcome(
            prepared,
            case_id=case.case_id,
            outcome_reference=reference,
            journal=journal,
        )
        return reference


def _raw_tool_results(result: ResearchRunResult) -> tuple[Any, ...]:
    return tuple(
        event.content for event in result.trace if event.type is TraceEventType.TOOL_RESULT
    )


def _budget_exhausted(result: ResearchRunResult) -> bool:
    failure = result.failure
    return bool(
        result.status is RunStatus.APPARATUS_FAILURE
        and failure is not None
        and (
            failure.exception_type
            in {"ModelCallBudgetExceededError", "TotalTokenBudgetExceededError"}
            or (
                result.metrics.model_calls >= result.config.max_model_calls
                and failure.kind is FailureKind.CONTRACT
            )
            or (
                result.config.max_total_tokens is not None
                and result.metrics.total_tokens >= result.config.max_total_tokens
                and failure.kind is FailureKind.CONTRACT
            )
        )
    )


def _default_runtime_factory(**kwargs: Any) -> ResearchRuntime:
    return LangGraphResearchRuntime(
        kwargs["config"],
        tools=kwargs["tools"],
        response_format=None,
    )


async def execute_run(
    spec_path: Path,
    *,
    repo_root: Path,
    runtime_factory: RuntimeFactory | None = None,
    resume_after_apparatus: bool = False,
) -> dict[str, Any]:
    """Execute only sealed cases; model misses continue and apparatus failures stop."""

    prepared = preflight_run_spec(spec_path, repo_root=repo_root, require_all_sealed=False)
    state = reconcile_run(prepared)
    if state["stopped"] and not resume_after_apparatus:
        return state
    if not state["stopped"] and resume_after_apparatus:
        raise ValueError("run has no apparatus-owned stop to resume")
    sealed = set(state["still_sealed"])
    remaining_cases = tuple(case for case in prepared.cases if case.case_id in sealed)
    capacity_attestation = _context_capacity_attestation(
        remaining_cases,
        prepared.runtime_config,
    )
    if state["stopped"]:
        if capacity_attestation is None:
            raise ValueError(
                "apparatus resume requires a model-pinned context capacity attestation"
            )
        _append_resumption(prepared, state, capacity_attestation)
        state = reconcile_run(prepared)
    elif state["still_sealed"] and state["resumption_count"]:
        _assert_active_provider_execution(prepared)
    factory = runtime_factory or _default_runtime_factory
    submitted = set(state["submitted"])
    for case in prepared.cases:
        if case.case_id in submitted:
            continue
        tools = build_case_tools(case.context)
        runtime = factory(
            config=prepared.runtime_config,
            tools=tools,
            context=case.context,
            case=case,
        )
        claim = claim_exposure_candidate(
            prepared.spec["exposure_ledger"],
            case.case_id,
            spec_snapshot=prepared.spec_reference,
            run_id=str(prepared.spec["run_id"]),
            repo_root=prepared.repo_root,
        )
        request = ResearchRequest(
            prompt=case.prompt,
            thread_id=f"{prepared.spec['run_id']}:{case.position:04d}:{case.case_id}",
            metadata={"case_id": case.case_id, "position": case.position},
        )
        result = await runtime.run(request)
        raw_completion = (
            result.raw_final_assistant_content
            if result.raw_final_assistant_content is not None
            else result.final_text
        )
        if not result.accounting_available:
            write_outcome(
                prepared,
                case=case,
                claim=claim,
                ownership="apparatus",
                outcome_kind="accounting_unavailable",
                completion_recovered=raw_completion is not None,
                raw_completion=raw_completion,
                runtime_result=result,
                error="runtime accounting is unavailable",
            )
            break
        try:
            observations = validate_raw_tool_results(case.context, _raw_tool_results(result))
        except Exception as exc:
            write_outcome(
                prepared,
                case=case,
                claim=claim,
                ownership="apparatus",
                outcome_kind="tool_result_leak_or_contract_failure",
                completion_recovered=raw_completion is not None,
                raw_completion=raw_completion,
                runtime_result=result,
                error=f"{type(exc).__name__}: {exc}",
            )
            break

        if raw_completion is None:
            if _budget_exhausted(result):
                write_outcome(
                    prepared,
                    case=case,
                    claim=claim,
                    ownership="model",
                    outcome_kind="model_budget_exhausted",
                    completion_recovered=False,
                    raw_completion=None,
                    runtime_result=result,
                    observations=[item.model_dump(mode="json") for item in observations],
                    error=result.failure.message if result.failure else None,
                )
                submitted.add(case.case_id)
                continue
            write_outcome(
                prepared,
                case=case,
                claim=claim,
                ownership="apparatus",
                outcome_kind="runtime_or_provider_without_completion",
                completion_recovered=False,
                raw_completion=None,
                runtime_result=result,
                observations=[item.model_dump(mode="json") for item in observations],
                error=result.failure.message if result.failure else "no recoverable completion",
            )
            break
        try:
            raw_brief = json.loads(raw_completion)
            brief = LegislativeCaseBrief.model_validate(raw_brief)
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
            write_outcome(
                prepared,
                case=case,
                claim=claim,
                ownership="model",
                outcome_kind="malformed_case_brief",
                completion_recovered=True,
                raw_completion=raw_completion,
                runtime_result=result,
                observations=[item.model_dump(mode="json") for item in observations],
                error=f"{type(exc).__name__}: {exc}",
            )
            submitted.add(case.case_id)
            continue
        try:
            evaluation = score_case_brief(
                brief,
                case.gold,
                observations,
                expected_source_digest=case.context.source_digest,
                accounting_available=result.accounting_available,
                model_calls=result.metrics.model_calls,
                max_model_calls=prepared.runtime_config.max_model_calls,
                total_tokens=result.metrics.total_tokens,
                max_total_tokens=prepared.max_total_tokens,
            )
        except Exception as exc:
            write_outcome(
                prepared,
                case=case,
                claim=claim,
                ownership="apparatus",
                outcome_kind="scorer_failure",
                completion_recovered=True,
                raw_completion=raw_completion,
                runtime_result=result,
                observations=[item.model_dump(mode="json") for item in observations],
                brief=brief.model_dump(mode="json"),
                error=f"{type(exc).__name__}: {exc}",
            )
            break
        if evaluation.harness.verdict.value != "pass":
            write_outcome(
                prepared,
                case=case,
                claim=claim,
                ownership="apparatus",
                outcome_kind="harness_invalid",
                completion_recovered=True,
                raw_completion=raw_completion,
                runtime_result=result,
                observations=[item.model_dump(mode="json") for item in observations],
                brief=brief.model_dump(mode="json"),
                error=", ".join(evaluation.harness.reasons),
            )
            break
        write_outcome(
            prepared,
            case=case,
            claim=claim,
            ownership="model",
            outcome_kind="scored_case_brief",
            completion_recovered=True,
            raw_completion=raw_completion,
            runtime_result=result,
            observations=[item.model_dump(mode="json") for item in observations],
            brief=brief.model_dump(mode="json"),
            scores=evaluation.model_dump(mode="json"),
        )
        submitted.add(case.case_id)
    return reconcile_run(prepared)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    preflight = subcommands.add_parser("preflight")
    preflight.add_argument("--spec", type=Path, required=True)
    preflight.add_argument("--repo-root", type=Path, default=None, help=argparse.SUPPRESS)
    preflight.add_argument(
        "--no-provider",
        action="store_true",
        help="prove admission and sealed state without constructing a provider",
    )
    live_run = subcommands.add_parser("run")
    live_run.add_argument("--spec", type=Path, required=True)
    live_run.add_argument("--repo-root", type=Path, default=None, help=argparse.SUPPRESS)
    live_run.add_argument(
        "--confirm-live-provider",
        action="store_true",
        help="acknowledge that cases will be claimed before live provider invocation",
    )
    live_run.add_argument(
        "--resume-after-apparatus",
        action="store_true",
        help="append an audited authorization and resume only capacity-safe sealed cases",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    repo_root = (
        args.repo_root.resolve()
        if args.repo_root is not None
        else Path(__file__).resolve().parents[2]
    )
    if args.command == "preflight":
        if not args.no_provider:
            raise SystemExit("preflight requires --no-provider")
        prepared = preflight_run_spec(args.spec, repo_root=repo_root, require_all_sealed=True)
        print(
            json.dumps(
                {
                    "schema_version": "bill-case-brief-preflight/v1",
                    "valid": True,
                    "provider_invoked": False,
                    "run_id": prepared.spec["run_id"],
                    "case_count": len(prepared.cases),
                    "submitted": [],
                    "still_sealed": [case.case_id for case in prepared.cases],
                    "scientific_manifest_sha256": prepared.spec["scientific_manifest_sha256"],
                    "runtime_fingerprint": prepared.runtime_config.fingerprint,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    if args.command == "run":
        if not args.confirm_live_provider:
            raise SystemExit("run requires --confirm-live-provider")
        state = asyncio.run(
            execute_run(
                args.spec,
                repo_root=repo_root,
                resume_after_apparatus=args.resume_after_apparatus,
            )
        )
        print(json.dumps(state, indent=2, sort_keys=True))
        return 1 if state.get("stopped") else 0
    raise AssertionError("unreachable command")


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "OUTCOME_JOURNAL_SCHEMA",
    "OUTCOME_SCHEMA",
    "PreparedCase",
    "PreparedRun",
    "RUN_SPEC_SCHEMA",
    "SCIENTIFIC_MANIFEST_SCHEMA",
    "execute_run",
    "main",
    "preflight_run_spec",
    "reconcile_run",
    "write_outcome",
]
