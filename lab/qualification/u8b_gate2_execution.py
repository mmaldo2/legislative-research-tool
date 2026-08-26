"""Prospective U8B Gate 2 authority, paid execution, and deterministic closure.

Nothing in this module authorizes a provider call merely by being imported.  The paid
entry point requires a committed execution-authority record that postdates the exact
implementation commit, re-authenticates the Gate 1 chain, and reserves the worst-case
cost before each external dispatch.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import zipfile
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.experiments.lift_instances import (
    TEMPLATE_LIFT_COVOTING,
    TEMPLATE_LIFT_PAIRWISE2,
    TEMPLATE_LIFT_PARTY,
)

from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .coverage import (
    ResolvedPairwiseCoverageAuthority,
    build_pairwise_coverage_authority,
    expectation_from_authority,
)
from .experiment_spec import (
    RuntimeDependencyContract,
    authenticate_runtime_dependency_contract,
    build_runtime_dependency_contract,
)
from .models import AuthorityModel, PairwiseCoverageCertificate, PairwiseCoverageExpectation
from .u8b_candidate_readiness_v2 import RuntimeDistribution, _runtime_distribution
from .u8b_selection_algorithm import SelectionCandidate
from .u8b_topup_selection import TemplatePolicy, _policy_contracts
from .u8b_topup_selection_successor import (
    ARCHIVE_PATH as FREEZE_ARCHIVE_PATH,
)
from .u8b_topup_selection_successor import (
    AUTHORITY_PATH as SUCCESSOR_AUTHORITY_PATH,
)
from .u8b_topup_selection_successor import (
    FREEZE_PATH as FREEZE_RECORD_PATH,
)
from .u8b_topup_selection_successor import (
    SuccessorAuthority,
    SuccessorFreezeRecord,
    load_verified_freeze,
)

MODULE_PATH = "lab/qualification/u8b_gate2_execution.py"
DOC_PATH = "docs/plans/2026-07-18-u8b-gate2-execution-authority.md"
AUTHORITY_PATH = "lab/qualification/specs/u8b_gate2_execution_authority.json"
PAIRWISE_COVERAGE_PATH = "lab/qualification/specs/u8b_gate2_pairwise_coverage.jsonl"
TOOL_SNAPSHOT_PATH = "lab/qualification/specs/u8b_gate2_tool_snapshot.zip"

EXPECTED_IMPLEMENTATION_COMMIT = "11a959a6ab345d86b4b61c06236ab13cc03d3ce8"
EXPECTED_AUTHORITY_COMMIT = "9a9e96686bfe06f7e97461ece0192218d7627e5c"
EXPECTED_FREEZE_COMMIT = "2896bdc"
EXPECTED_SUCCESSOR_AUTHORITY_RECORD_SHA256 = (
    "59225d0e6a876a460f05c33dfe279f4dd50d18c8c145f6aa036c612ad347a5a3"
)
EXPECTED_FREEZE_RECORD_SHA256 = "194176386f3f291ef8bff1dbd72695f5127f0aba52d63a36b5b0c19cb3d3ba14"
EXPECTED_FREEZE_ARCHIVE_SHA256 = "124346c93bb893dee78442d8dd5cbaf753e3b50227c3efadcc0206e1da06ed9b"
EXPECTED_SELECTED_SHA256 = "1053e9ec3bd6e44a3647dd6987f6fa6cc0093e36cb1f7d715f79fa85dc84d782"

HARD_CAP_USD = Decimal("60.00000000")
TEACHER_EPISODE_CAP_USD = Decimal("0.40000000")
TINKER_PREFILL_PER_MTOK = Decimal("0.22000000")
TINKER_SAMPLE_PER_MTOK = Decimal("0.67000000")
TEACHER_FALLBACK_INPUT_PER_MTOK = Decimal("3.00000000")
TEACHER_FALLBACK_OUTPUT_PER_MTOK = Decimal("15.00000000")

EXPECTED_STRATA = (
    ("covoting_answerable", 6, "claude-sonnet-4-6"),
    ("covoting_crossbody_empty", 74, "claude-sonnet-4-6"),
    ("pairwise2_answerable", 38, "claude-sonnet-4-6"),
    ("pairwise2_refusal", 10, "claude-sonnet-4-6"),
    ("party_at_vote_control", 20, "r4sft0-ep2"),
    ("party_at_vote_switcher", 11, "r4sft0-ep2"),
    ("party_at_vote_refusal", 3, "r4sft0-ep2"),
)

IMPLEMENTATION_PATHS = (
    ".gitattributes",
    DOC_PATH,
    MODULE_PATH,
    TOOL_SNAPSHOT_PATH,
    "lab/qualification/u8b_gate2_runtime.py",
    "lab/qualification/side_effect_inventory.py",
    "lab/solvers.py",
    "lab/openmodel_driver.py",
    "tests/test_lab/test_qualification_u8b_gate2_execution.py",
    "tests/test_lab/test_qualification_u8b_gate2_runtime.py",
    "tests/test_lab/test_agent_sdk_backend.py",
    "tests/test_lab/test_openmodel_driver.py",
)


def _git(repo: Path, *args: str, check: bool = True) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
    )
    if check and result.returncode:
        raise ValueError(
            f"git {' '.join(args)} failed: {result.stderr.decode(errors='replace').strip()}"
        )
    return result.stdout


def _full_commit(repo: Path, value: str) -> str:
    commit = _git(repo, "rev-parse", f"{value}^{{commit}}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"invalid commit identity for {value!r}")
    return commit


def _assert_ancestor(repo: Path, earlier: str, later: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", earlier, later],
        check=False,
        capture_output=True,
    )
    if result.returncode != 0 or earlier == later:
        raise ValueError(f"required commit ordering is absent: {earlier} -> {later}")


def _assert_path_at_commit(repo: Path, commit: str, relative: str) -> bytes:
    committed = _git(repo, "show", f"{commit}:{relative}")
    current = (repo / relative).read_bytes()
    if committed != current:
        raise ValueError(f"{relative} differs from committed authority bytes at {commit}")
    return current


class Gate1Evidence(AuthorityModel):
    implementation_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    freeze_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    successor_authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    freeze_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    freeze_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_identities_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def authenticate_gate1(repo: Path) -> Gate1Evidence:
    """Authenticate the append-only implementation -> authority -> freeze chain."""

    repo = repo.resolve()
    implementation = _full_commit(repo, EXPECTED_IMPLEMENTATION_COMMIT)
    authority_commit = _full_commit(repo, EXPECTED_AUTHORITY_COMMIT)
    freeze_commit = _full_commit(repo, EXPECTED_FREEZE_COMMIT)
    if implementation != EXPECTED_IMPLEMENTATION_COMMIT:
        raise ValueError("Gate 1 implementation commit is not the frozen commit")
    if authority_commit != EXPECTED_AUTHORITY_COMMIT:
        raise ValueError("Gate 1 authority commit is not the frozen commit")
    _assert_ancestor(repo, implementation, authority_commit)
    _assert_ancestor(repo, authority_commit, freeze_commit)

    authority_payload = _assert_path_at_commit(repo, authority_commit, SUCCESSOR_AUTHORITY_PATH)
    authority = validate_canonical_bytes(authority_payload, SuccessorAuthority)
    if (
        authority.record_sha256 != EXPECTED_SUCCESSOR_AUTHORITY_RECORD_SHA256
        or authority.implementation_closure.implementation_commit_sha != implementation
    ):
        raise ValueError("Gate 1 successor authority identity moved")

    freeze_payload = _assert_path_at_commit(repo, freeze_commit, FREEZE_RECORD_PATH)
    archive_payload = _assert_path_at_commit(repo, freeze_commit, FREEZE_ARCHIVE_PATH)
    freeze = validate_canonical_bytes(freeze_payload, SuccessorFreezeRecord)
    if (
        freeze.record_sha256 != EXPECTED_FREEZE_RECORD_SHA256
        or freeze.authority_commit_sha != authority_commit
        or freeze.authority_record_sha256 != authority.record_sha256
        or freeze.archive_sha256 != EXPECTED_FREEZE_ARCHIVE_SHA256
        or sha256_bytes(archive_payload) != EXPECTED_FREEZE_ARCHIVE_SHA256
        or freeze.selected_identities_sha256 != EXPECTED_SELECTED_SHA256
    ):
        raise ValueError("Gate 1 freeze identity moved")
    return Gate1Evidence(
        implementation_commit_sha=implementation,
        authority_commit_sha=authority_commit,
        freeze_commit_sha=freeze_commit,
        successor_authority_record_sha256=authority.record_sha256,
        freeze_record_sha256=freeze.record_sha256,
        freeze_archive_sha256=freeze.archive_sha256,
        source_snapshot_sha256=authority.source_snapshot_sha256,
        selected_identities_sha256=freeze.selected_identities_sha256,
    )


def _archive_member(archive_payload: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(archive_payload)) as archive:
        names = tuple(archive.namelist())
        if len(names) != len(set(names)) or name not in names:
            raise ValueError(f"Gate 1 archive lacks a unique {name}")
        return archive.read(name)


def _jsonl_models(payload: bytes, model_type: type[AuthorityModel]) -> tuple[Any, ...]:
    rows = []
    for number, line in enumerate(payload.splitlines(keepends=True), start=1):
        if not line.endswith(b"\n"):
            raise ValueError(f"canonical JSONL row {number} lacks newline")
        try:
            rows.append(model_type.model_validate_json(line))
        except ValueError as exc:
            raise ValueError(f"invalid canonical JSONL row {number}") from exc
    return tuple(rows)


def load_frozen_candidates(
    repo: Path, evidence: Gate1Evidence | None = None
) -> tuple[SelectionCandidate, ...]:
    """Return only candidates from the deterministically reconstructed frozen archive."""

    repo = repo.resolve()
    evidence = evidence or authenticate_gate1(repo)
    verified = load_verified_freeze(repo)
    if (
        verified.record_sha256 != evidence.freeze_record_sha256
        or verified.archive_sha256 != evidence.freeze_archive_sha256
    ):
        raise ValueError("deterministic Gate 1 reconstruction differs from commit evidence")
    archive_payload = (repo / FREEZE_ARCHIVE_PATH).read_bytes()
    selected_payload = _archive_member(archive_payload, "selected_identities.jsonl")
    if sha256_bytes(selected_payload) != evidence.selected_identities_sha256:
        raise ValueError("selected identity payload differs from Gate 1 evidence")
    candidates = _jsonl_models(selected_payload, SelectionCandidate)
    if len(candidates) != 162 or len({item.candidate_id for item in candidates}) != 162:
        raise ValueError("Gate 2 requires exactly 162 unique frozen candidates")
    return candidates


class Gate2ScheduleItem(AuthorityModel):
    schedule_position: int = Field(ge=0)
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    template_id: str
    stratum: str
    generating_policy_kind: Literal["teacher", "self-distill"]
    generating_policy: Literal["claude-sonnet-4-6", "r4sft0-ep2"]
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidate_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    external_episode_retries: Literal[0] = 0
    exclusion_or_replacement_permitted: Literal[False] = False


class Gate2PairwiseCoverageRow(AuthorityModel):
    schema_version: Literal["u8b-gate2-pairwise-coverage/v1"] = "u8b-gate2-pairwise-coverage/v1"
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    certificate: PairwiseCoverageCertificate
    expectation: PairwiseCoverageExpectation
    expected_records: tuple[tuple[str, str, str], ...]
    expected_answer: dict[str, int]
    row_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2PairwiseCoverageRow:
        if self.candidate_id != self.certificate.candidate_id:
            raise ValueError("Gate 2 pairwise candidate differs from its certificate")
        if self.expectation != expectation_from_authority(
            ResolvedPairwiseCoverageAuthority(
                certificate=self.certificate,
                expected_records=self.expected_records,
            )
        ):
            raise ValueError("Gate 2 pairwise expectation differs from its certificate")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"row_sha256"}))
        if self.row_sha256 != expected:
            raise ValueError("Gate 2 pairwise coverage row digest differs")
        return self


class Gate2TokenizerBinding(AuthorityModel):
    schema_version: Literal["u8b-gate2-tokenizer-binding/v1"] = "u8b-gate2-tokenizer-binding/v1"
    model_id: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    renderer_name: Literal["qwen3_5_disable_thinking"] = "qwen3_5_disable_thinking"
    tokenizer_class: str
    cached_snapshot_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    cached_snapshot_files_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    backend_tokenizer_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    chat_template_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    special_tokens_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    stop_sequences: tuple[int, ...]
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _digest(self) -> Gate2TokenizerBinding:
        if not self.stop_sequences or any(token < 0 for token in self.stop_sequences):
            raise ValueError("Gate 2 tokenizer binding has invalid stop sequences")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Gate 2 tokenizer binding digest differs")
        return self


def load_cached_gate2_tokenizer():
    """Load the exact existing Qwen snapshot; no hub API or network fallback is reachable."""

    from huggingface_hub.constants import HF_HUB_CACHE
    from transformers.models.auto.tokenization_auto import AutoTokenizer

    cache_root = Path(os.environ.get("HF_HUB_CACHE", HF_HUB_CACHE)).resolve()
    model_root = cache_root / "models--Qwen--Qwen3.5-4B"
    ref_path = model_root / "refs" / "main"
    if not ref_path.is_file():
        raise RuntimeError("Gate 2 cached tokenizer main ref is absent")
    revision = ref_path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise RuntimeError("Gate 2 cached tokenizer revision is malformed")
    snapshot = (model_root / "snapshots" / revision).resolve()
    try:
        snapshot.relative_to(model_root.resolve())
    except ValueError as exc:
        raise RuntimeError("Gate 2 cached tokenizer snapshot escapes its model cache") from exc
    if not snapshot.is_dir():
        raise RuntimeError("Gate 2 cached tokenizer snapshot is absent")
    files = tuple(
        {
            "path": path.relative_to(snapshot).as_posix(),
            "sha256": sha256_bytes(path.read_bytes()),
            "size_bytes": path.stat().st_size,
        }
        for path in sorted(item for item in snapshot.rglob("*") if item.is_file())
    )
    if not files:
        raise RuntimeError("Gate 2 cached tokenizer snapshot is empty")
    tokenizer = AutoTokenizer.from_pretrained(
        snapshot,
        local_files_only=True,
        trust_remote_code=False,
    )
    return tokenizer, revision, files


def build_tokenizer_binding() -> Gate2TokenizerBinding:
    """Bind the exact local historical tokenizer and renderer without network fallback."""

    from tinker_cookbook import model_info, renderers

    from lab.openmodel_driver import _DISABLE_THINKING_RENDERER

    tokenizer, revision, files = load_cached_gate2_tokenizer()
    base_name = model_info.get_recommended_renderer_name("Qwen/Qwen3.5-4B")
    renderer_name = _DISABLE_THINKING_RENDERER.get(base_name, base_name)
    if renderer_name != "qwen3_5_disable_thinking":
        raise ValueError("Gate 2 historical renderer identity moved")
    renderer = renderers.get_renderer(renderer_name, tokenizer, model_name="Qwen/Qwen3.5-4B")
    backend = tokenizer.backend_tokenizer.to_str()
    chat_template = str(getattr(tokenizer, "chat_template", None))
    special_tokens = getattr(tokenizer, "special_tokens_map", {})
    values = {
        "tokenizer_class": f"{type(tokenizer).__module__}.{type(tokenizer).__name__}",
        "cached_snapshot_revision": revision,
        "cached_snapshot_files_sha256": sha256_digest(files),
        "backend_tokenizer_sha256": sha256_bytes(backend.encode("utf-8")),
        "chat_template_sha256": sha256_bytes(chat_template.encode("utf-8")),
        "special_tokens_sha256": sha256_digest(special_tokens),
        "stop_sequences": tuple(renderer.get_stop_sequences()),
    }
    draft = Gate2TokenizerBinding.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return Gate2TokenizerBinding(**payload, record_sha256=sha256_digest(payload))


class Gate2RetryContract(AuthorityModel):
    external_episode_retries: Literal[0] = 0
    replacement_identities: Literal[False] = False
    seed_search: Literal[False] = False
    tinker_client_retry_logic: Literal["disabled"] = "disabled"
    tinker_provider_send_attempts_per_turn: Literal[1] = 1
    agent_sdk_application_retries: Literal[0] = 0
    agent_sdk_internal_transport_behavior: Literal[
        "opaque_but_pinned_to_exact_distribution_bytes_and_per_episode_budget"
    ] = "opaque_but_pinned_to_exact_distribution_bytes_and_per_episode_budget"
    unknown_dispatch_cost_retained_at_reserved_maximum: Literal[True] = True
    apparatus_incident_stops_before_next_identity: Literal[True] = True


class Gate2ExecutionAuthority(AuthorityModel):
    schema_version: Literal["u8b-gate2-execution-authority/v1"] = "u8b-gate2-execution-authority/v1"
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    implementation: RuntimeDependencyContract
    gate1: Gate1Evidence
    freeze_record_path: Literal[FREEZE_RECORD_PATH] = FREEZE_RECORD_PATH
    freeze_archive_path: Literal[FREEZE_ARCHIVE_PATH] = FREEZE_ARCHIVE_PATH
    schedule: tuple[Gate2ScheduleItem, ...]
    schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    policies: tuple[TemplatePolicy, ...]
    runtime_distributions: tuple[RuntimeDistribution, ...]
    tokenizer_binding: Gate2TokenizerBinding
    pairwise_coverage_path: Literal[PAIRWISE_COVERAGE_PATH] = PAIRWISE_COVERAGE_PATH
    pairwise_coverage_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pairwise_coverage_rows: Literal[38] = 38
    tool_snapshot_path: Literal[TOOL_SNAPSHOT_PATH] = TOOL_SNAPSHOT_PATH
    tool_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    tool_snapshot_rows: Literal[13848] = 13848
    tool_snapshot_vote_records: Literal[5399568] = 5399568
    hard_cap_usd: Literal["60.00000000"] = "60.00000000"
    teacher_episode_cap_usd: Literal["0.40000000"] = "0.40000000"
    tinker_prefill_usd_per_million_tokens: Literal["0.22000000"] = "0.22000000"
    tinker_sample_usd_per_million_tokens: Literal["0.67000000"] = "0.67000000"
    teacher_null_cost_fallback_input_usd_per_million_tokens: Literal["3.00000000"] = "3.00000000"
    teacher_null_cost_fallback_output_usd_per_million_tokens: Literal["15.00000000"] = "15.00000000"
    retry_contract: Gate2RetryContract
    user_authorized_transmission_scope: Literal[
        "162_frozen_prompts_tool_context_observations_interactions_outputs_to_anthropic_and_tinker"
    ] = "162_frozen_prompts_tool_context_observations_interactions_outputs_to_anthropic_and_tinker"
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    provider_calls_before_authority_commit: Literal[0] = 0
    actual_cost_before_authority_commit_usd: Literal["0.00"] = "0.00"
    status: Literal["AUTHORIZED/NO_PROVIDER_CALLS"] = "AUTHORIZED/NO_PROVIDER_CALLS"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2ExecutionAuthority:
        if len(self.schedule) != 162:
            raise ValueError("Gate 2 authority requires exactly 162 scheduled identities")
        if self.schedule_sha256 != sha256_digest(self.schedule):
            raise ValueError("Gate 2 schedule digest differs")
        if tuple(item.schedule_position for item in self.schedule) != tuple(range(162)):
            raise ValueError("Gate 2 schedule positions differ")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Gate 2 execution authority digest differs")
        return self


def _policy_for(candidate: SelectionCandidate) -> tuple[str, str]:
    if candidate.template_id in {TEMPLATE_LIFT_COVOTING, TEMPLATE_LIFT_PAIRWISE2}:
        return "teacher", "claude-sonnet-4-6"
    if candidate.template_id == TEMPLATE_LIFT_PARTY:
        return "self-distill", "r4sft0-ep2"
    raise ValueError(f"unrecognized frozen Gate 2 template {candidate.template_id!r}")


def build_execution_schedule(
    candidates: tuple[SelectionCandidate, ...],
) -> tuple[Gate2ScheduleItem, ...]:
    """Bind archive order; never sort, sample, substitute, or seed-search here."""

    items = []
    for position, candidate in enumerate(candidates):
        kind, identity = _policy_for(candidate)
        items.append(
            Gate2ScheduleItem(
                schedule_position=position,
                candidate_id=candidate.candidate_id,
                template_id=candidate.template_id,
                stratum=candidate.stratum,
                generating_policy_kind=kind,
                generating_policy=identity,
                prompt_sha256=sha256_digest(candidate.prompt),
                candidate_sha256=sha256_digest(candidate),
            )
        )
    schedule = tuple(items)
    counts = Counter(item.stratum for item in schedule)
    expected_counts = Counter({stratum: count for stratum, count, _ in EXPECTED_STRATA})
    policies = Counter(item.generating_policy for item in schedule)
    if counts != expected_counts or policies != Counter(
        {"claude-sonnet-4-6": 128, "r4sft0-ep2": 34}
    ):
        raise ValueError("Gate 2 schedule differs from the frozen allocation")
    if len({item.candidate_id for item in schedule}) != len(schedule):
        raise ValueError("Gate 2 schedule repeats a frozen identity")
    return schedule


def _parse_source_snapshot(
    payload: bytes,
    *,
    expected_sha256: str,
) -> tuple[dict[str, Any], ...]:
    if sha256_bytes(payload) != expected_sha256:
        raise ValueError("frozen source snapshot differs from Gate 1 authority")
    rows = []
    for number, line in enumerate(payload.splitlines(keepends=True), start=1):
        if not line.endswith(b"\n"):
            raise ValueError(f"source snapshot row {number} lacks newline")
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"source snapshot row {number} is malformed") from exc
        if not isinstance(row, dict):
            raise ValueError(f"source snapshot row {number} is not an object")
        rows.append(row)
    return tuple(rows)


def _source_snapshot_rows(
    repo: Path,
    gate1: Gate1Evidence,
) -> tuple[dict[str, Any], ...]:
    archive_payload = (repo / FREEZE_ARCHIVE_PATH).read_bytes()
    payload = _archive_member(archive_payload, "source_snapshot.jsonl")
    return _parse_source_snapshot(payload, expected_sha256=gate1.source_snapshot_sha256)


_TOOL_SNAPSHOT_MEMBER = "vote_events.jsonl"
TOOL_SNAPSHOT_VOTE_RECORDS = 5_399_568
_TOOL_SNAPSHOT_KEYS = frozenset(
    {
        "vote_event_id",
        "bill_id",
        "chamber",
        "vote_date",
        "motion_text",
        "result",
        "yes_count",
        "no_count",
        "other_count",
        "records",
    }
)


def _tool_snapshot_zip_info() -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(_TOOL_SNAPSHOT_MEMBER, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    return info


def validate_tool_snapshot_payload(
    payload: bytes,
    source: tuple[dict[str, Any], ...],
) -> tuple[dict[str, Any], ...]:
    rows = []
    record_count = 0
    person_pool: dict[str, str] = {}
    option_pool: dict[str, str] = {}
    people = {row["person_id"] for row in source if row.get("source_type") == "person"}
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if archive.namelist() != [_TOOL_SNAPSHOT_MEMBER] or archive.comment:
            raise ValueError("Gate 2 tool snapshot archive population differs")
        info = archive.getinfo(_TOOL_SNAPSHOT_MEMBER)
        expected_info = _tool_snapshot_zip_info()
        if (
            info.date_time != expected_info.date_time
            or info.compress_type != expected_info.compress_type
            or info.create_system != expected_info.create_system
            or info.external_attr != expected_info.external_attr
            or info.extra
            or info.comment
        ):
            raise ValueError("Gate 2 tool snapshot archive metadata differs")
        with archive.open(info) as stream:
            for number, line in enumerate(stream, start=1):
                if not line.endswith(b"\n"):
                    raise ValueError(f"Gate 2 tool snapshot row {number} lacks newline")
                try:
                    row = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(f"Gate 2 tool snapshot row {number} is malformed") from exc
                records = row.get("records") if isinstance(row, dict) else None
                if (
                    not isinstance(row, dict)
                    or set(row) != _TOOL_SNAPSHOT_KEYS
                    or not all(
                        isinstance(row.get(key), str) and row[key]
                        for key in ("vote_event_id", "bill_id", "chamber")
                    )
                    or (row.get("vote_date") is not None and not isinstance(row["vote_date"], str))
                    or any(
                        row.get(key) is not None and not isinstance(row[key], str)
                        for key in ("motion_text", "result")
                    )
                    or any(
                        row.get(key) is not None
                        and (
                            isinstance(row[key], bool)
                            or not isinstance(row[key], int)
                            or row[key] < 0
                        )
                        for key in ("yes_count", "no_count", "other_count")
                    )
                    or not isinstance(records, list)
                ):
                    raise ValueError(f"Gate 2 tool snapshot row {number} has an invalid shape")
                normalized_records = []
                previous_person = None
                for record in records:
                    if (
                        not isinstance(record, list)
                        or len(record) != 2
                        or not all(isinstance(value, str) and value for value in record)
                        or record[0] not in people
                        or (previous_person is not None and record[0] <= previous_person)
                    ):
                        raise ValueError(
                            f"Gate 2 tool snapshot row {number} has invalid vote records"
                        )
                    previous_person = record[0]
                    person_id = person_pool.setdefault(record[0], record[0])
                    option = option_pool.setdefault(record[1], record[1])
                    normalized_records.append((person_id, option))
                if line != canonical_json_bytes(row) + b"\n":
                    raise ValueError(f"Gate 2 tool snapshot row {number} is not canonical")
                row["records"] = tuple(normalized_records)
                record_count += len(normalized_records)
                rows.append(row)
    if (
        len(rows) != 13_848
        or len({row["vote_event_id"] for row in rows}) != len(rows)
        or rows != sorted(rows, key=lambda row: row["vote_event_id"])
        or record_count != TOOL_SNAPSHOT_VOTE_RECORDS
    ):
        raise ValueError("Gate 2 tool snapshot population or canonical order differs")
    frozen_events = {
        row["vote_event_id"]: row
        for row in source
        if row.get("source_type") == "vote_event_universe"
    }
    if len(frozen_events) != 13_848 or set(frozen_events) != {row["vote_event_id"] for row in rows}:
        raise ValueError("Gate 2 tool snapshot event population differs from the Gate 1 source")
    for row in rows:
        frozen = frozen_events[row["vote_event_id"]]
        if any(row[key] != frozen[key] for key in ("bill_id", "chamber", "vote_date")):
            raise ValueError("Gate 2 tool snapshot core event identity differs from Gate 1")
    return tuple(rows)


def build_tool_snapshot_from_database(repo: Path) -> bytes:
    """Freeze every event and voter record needed by the unrestricted product tool."""

    import psycopg2

    from lab.harness import get_db_url

    repo = repo.resolve()
    gate1 = authenticate_gate1(repo)
    source = _source_snapshot_rows(repo, gate1)
    frozen_events = {
        row["vote_event_id"]: row
        for row in source
        if row.get("source_type") == "vote_event_universe"
    }
    people = {row["person_id"] for row in source if row.get("source_type") == "person"}
    connection = psycopg2.connect(get_db_url())
    event_count = record_count = 0
    buffer = io.BytesIO()
    try:
        connection.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        cursor = connection.cursor(name="u8b_gate2_complete_tool_snapshot")
        cursor.itersize = 10_000
        cursor.execute(
            """
            SELECT ve.id, ve.bill_id, ve.chamber, ve.vote_date, ve.motion_text, ve.result,
                   ve.yes_count, ve.no_count, ve.other_count, vr.person_id, vr."option"
            FROM vote_events ve
            LEFT JOIN vote_records vr ON vr.vote_event_id = ve.id
            ORDER BY ve.id, vr.person_id
            """
        )
        with zipfile.ZipFile(
            buffer,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as archive:
            with archive.open(_tool_snapshot_zip_info(), "w") as stream:
                current: dict[str, Any] | None = None
                for (
                    event_id,
                    bill_id,
                    chamber,
                    vote_date,
                    motion_text,
                    result,
                    yes_count,
                    no_count,
                    other_count,
                    person_id,
                    option,
                ) in cursor:
                    if current is None or current["vote_event_id"] != event_id:
                        if current is not None:
                            current["records"].sort(key=lambda record: record[0])
                            stream.write(canonical_json_bytes(current) + b"\n")
                            event_count += 1
                        frozen = frozen_events.get(event_id)
                        if (
                            frozen is None
                            or frozen["bill_id"] != bill_id
                            or frozen["chamber"] != chamber
                            or frozen["vote_date"] != (vote_date.isoformat() if vote_date else None)
                        ):
                            raise ValueError(
                                "live tool snapshot event differs from the Gate 1 universe"
                            )
                        current = {
                            "vote_event_id": event_id,
                            "bill_id": bill_id,
                            "chamber": chamber,
                            "vote_date": vote_date.isoformat() if vote_date else None,
                            "motion_text": motion_text,
                            "result": result,
                            "yes_count": yes_count,
                            "no_count": no_count,
                            "other_count": other_count,
                            "records": [],
                        }
                    if person_id is not None:
                        if person_id not in people or not isinstance(option, str) or not option:
                            raise ValueError("live tool snapshot voter records are invalid")
                        current["records"].append([person_id, option])
                        record_count += 1
                if current is not None:
                    current["records"].sort(key=lambda record: record[0])
                    stream.write(canonical_json_bytes(current) + b"\n")
                    event_count += 1
        cursor.close()
        connection.rollback()
    finally:
        connection.close()
    if (
        event_count != 13_848
        or record_count != TOOL_SNAPSHOT_VOTE_RECORDS
        or event_count != len(frozen_events)
    ):
        raise ValueError("live tool snapshot population differs")
    return buffer.getvalue()


def write_tool_snapshot(repo: Path) -> bytes:
    from .store import atomic_write

    repo = repo.resolve()
    payload = build_tool_snapshot_from_database(repo)
    destination = repo / TOOL_SNAPSHOT_PATH
    if destination.exists() and destination.read_bytes() != payload:
        raise ValueError("refusing to replace divergent Gate 2 tool snapshot")
    atomic_write(destination, payload)
    return payload


def load_tool_snapshot(
    repo: Path,
    gate1: Gate1Evidence,
) -> tuple[tuple[dict[str, Any], ...], bytes]:
    source = _source_snapshot_rows(repo, gate1)
    payload = (repo / TOOL_SNAPSHOT_PATH).read_bytes()
    return validate_tool_snapshot_payload(payload, source), payload


def build_pairwise_coverage_rows_from_source(
    candidates: tuple[SelectionCandidate, ...],
    gate1: Gate1Evidence,
    source: tuple[dict[str, Any], ...],
) -> tuple[Gate2PairwiseCoverageRow, ...]:
    """Build completeness authority from exact frozen rows, never from live DB state."""

    names = {
        row["person_id"]: row["name"]
        for row in source
        if row.get("source_type") == "person"
        and isinstance(row.get("person_id"), str)
        and isinstance(row.get("name"), str)
    }
    by_person: dict[str, list[tuple[str, str]]] = {}
    for row in source:
        if row.get("source_type") != "bill_linked_118_vote" or row.get("chamber") != "house":
            continue
        person_id = row.get("person_id")
        event_id = row.get("vote_event_id")
        option = row.get("option")
        if not all(isinstance(value, str) and value for value in (person_id, event_id, option)):
            raise ValueError("frozen pairwise source row is incomplete")
        by_person.setdefault(person_id, []).append((event_id, option))

    rows = []
    selected = [
        item
        for item in candidates
        if item.template_id == TEMPLATE_LIFT_PAIRWISE2 and not item.is_refusal
    ]
    if len(selected) != 38:
        raise ValueError("Gate 2 pairwise completeness authority requires 38 answerable rows")
    for candidate in selected:
        people = tuple(candidate.params.get(key) for key in ("person_a", "person_b"))
        if len(people) != 2 or any(
            person not in names or person not in by_person for person in people
        ):
            raise ValueError("pairwise candidate is absent from the frozen source snapshot")
        authority = build_pairwise_coverage_authority(
            candidate_id=candidate.candidate_id,
            prompt=candidate.prompt,
            params=candidate.params,
            expected_records={person: by_person[person] for person in people},
            resolution_names=(names[people[0]], names[people[1]]),
            source_snapshot_sha256=gate1.source_snapshot_sha256,
            # The coverage schema predates U8B and retains legacy field names.  For these
            # append-only rows the three fields carry the exact Gate 1 authority, freeze, and
            # selected-population identities respectively; the execution document makes that
            # role assignment explicit and no U3/U4 scientific authority is implied.
            u3_root_sha256=gate1.successor_authority_record_sha256,
            u4_root_sha256=gate1.freeze_record_sha256,
            u4_manifest_sha256=gate1.selected_identities_sha256,
        )
        if not isinstance(candidate.gold, dict) or set(candidate.gold) != {
            "agreements",
            "shared_events",
        }:
            raise ValueError("pairwise candidate gold shape differs from the corrected evaluator")
        values = {
            "candidate_id": candidate.candidate_id,
            "certificate": authority.certificate,
            "expectation": expectation_from_authority(authority),
            "expected_records": authority.expected_records,
            "expected_answer": candidate.gold,
        }
        draft = Gate2PairwiseCoverageRow.model_construct(**values, row_sha256="0" * 64)
        payload = draft.model_dump(mode="python", exclude={"row_sha256"})
        rows.append(Gate2PairwiseCoverageRow(**payload, row_sha256=sha256_digest(payload)))
    return tuple(rows)


def build_pairwise_coverage_rows(
    repo: Path,
    candidates: tuple[SelectionCandidate, ...],
    gate1: Gate1Evidence,
) -> tuple[Gate2PairwiseCoverageRow, ...]:
    source = _source_snapshot_rows(repo, gate1)
    return build_pairwise_coverage_rows_from_source(candidates, gate1, source)


def _canonical_jsonl(rows: tuple[AuthorityModel, ...]) -> bytes:
    from .canonical import canonical_json_bytes

    return b"".join(canonical_json_bytes(row) + b"\n" for row in rows)


def _implementation_commit(repo: Path) -> str:
    commit = _git(repo, "log", "-1", "--format=%H", "--", *IMPLEMENTATION_PATHS).decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Gate 2 implementation is not committed")
    for relative in IMPLEMENTATION_PATHS:
        _assert_path_at_commit(repo, commit, relative)
    return commit


def build_execution_authority(
    repo: Path,
) -> tuple[Gate2ExecutionAuthority, bytes]:
    repo = repo.resolve()
    gate1 = authenticate_gate1(repo)
    candidates = load_frozen_candidates(repo, gate1)
    schedule = build_execution_schedule(candidates)
    coverage_rows = build_pairwise_coverage_rows(repo, candidates, gate1)
    coverage_payload = _canonical_jsonl(coverage_rows)
    tool_rows, tool_payload = load_tool_snapshot(repo, gate1)
    implementation_commit = _implementation_commit(repo)
    implementation = build_runtime_dependency_contract(repo, implementation_commit)
    parent_authority = validate_canonical_bytes(
        (repo / SUCCESSOR_AUTHORITY_PATH).read_bytes(), SuccessorAuthority
    )
    policies = _policy_contracts()
    if policies != parent_authority.policies:
        raise ValueError("runtime policies differ from the frozen Gate 1 authority")
    distributions = tuple(
        sorted(
            (
                _runtime_distribution("claude-agent-sdk"),
                _runtime_distribution("tinker"),
                _runtime_distribution("tinker-cookbook"),
                _runtime_distribution("tokenizers"),
                _runtime_distribution("transformers"),
            ),
            key=lambda item: item.name,
        )
    )
    values = {
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "implementation": implementation,
        "gate1": gate1,
        "schedule": schedule,
        "schedule_sha256": sha256_digest(schedule),
        "policies": policies,
        "runtime_distributions": distributions,
        "tokenizer_binding": build_tokenizer_binding(),
        "pairwise_coverage_sha256": sha256_bytes(coverage_payload),
        "tool_snapshot_sha256": sha256_bytes(tool_payload),
        "tool_snapshot_rows": len(tool_rows),
        "tool_snapshot_vote_records": sum(len(row["records"]) for row in tool_rows),
        "retry_contract": Gate2RetryContract(),
    }
    draft = Gate2ExecutionAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    authority = Gate2ExecutionAuthority(**payload, record_sha256=sha256_digest(payload))
    return authority, coverage_payload


def write_execution_authority(repo: Path) -> Gate2ExecutionAuthority:
    from .canonical import canonical_json_bytes
    from .store import atomic_write
    from .u8b_gate2_feasibility import require_teacher_budget_feasibility

    repo = repo.resolve()
    require_teacher_budget_feasibility(repo, TEACHER_EPISODE_CAP_USD)
    authority, coverage_payload = build_execution_authority(repo)
    for relative, payload in (
        (PAIRWISE_COVERAGE_PATH, coverage_payload),
        (AUTHORITY_PATH, canonical_json_bytes(authority)),
    ):
        destination = repo / relative
        if destination.exists() and destination.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent Gate 2 authority: {relative}")
        atomic_write(destination, payload)
    return authority


def _authority_commit(repo: Path, authority: Gate2ExecutionAuthority) -> str:
    commit = _git(repo, "log", "-1", "--format=%H", "--", AUTHORITY_PATH).decode().strip()
    commit = _full_commit(repo, commit)
    _assert_path_at_commit(repo, commit, AUTHORITY_PATH)
    _assert_path_at_commit(repo, commit, PAIRWISE_COVERAGE_PATH)
    _assert_ancestor(repo, authority.implementation.implementation_commit_sha, commit)
    return commit


def load_execution_authority(repo: Path) -> tuple[Gate2ExecutionAuthority, str]:
    repo = repo.resolve()
    authority = validate_canonical_bytes(
        (repo / AUTHORITY_PATH).read_bytes(), Gate2ExecutionAuthority
    )
    rebuilt, coverage_payload = build_execution_authority(repo)
    if authority != rebuilt:
        raise ValueError("stored Gate 2 execution authority differs from deterministic rebuild")
    if (repo / PAIRWISE_COVERAGE_PATH).read_bytes() != coverage_payload:
        raise ValueError("stored Gate 2 pairwise coverage differs from deterministic rebuild")
    commit = _authority_commit(repo, authority)
    return authority, commit


_UNTRACKED_RUNTIME_SUFFIXES = frozenset(
    {
        ".bat",
        ".cmd",
        ".dll",
        ".dylib",
        ".exe",
        ".ps1",
        ".pth",
        ".py",
        ".pyc",
        ".pyd",
        ".pyi",
        ".pyo",
        ".so",
    }
)
_RUNTIME_INJECTION_ROOT_NAMES = frozenset({"sitecustomize.py", "usercustomize.py"})


def _assert_no_untracked_runtime_code(repo: Path) -> None:
    """Reject uncommitted files that could alter the paid Python/provider runtime."""

    payload = _git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    offenders = [name for name in sorted(_RUNTIME_INJECTION_ROOT_NAMES) if (repo / name).is_file()]
    for encoded in payload.split(b"\0"):
        if not encoded:
            continue
        relative = encoded.decode("utf-8", errors="surrogateescape")
        path = Path(relative)
        if (
            path.suffix.casefold() in _UNTRACKED_RUNTIME_SUFFIXES
            or path.name.casefold() in _RUNTIME_INJECTION_ROOT_NAMES
        ):
            offenders.append(relative)
    if offenders:
        rendered = ", ".join(sorted(offenders))
        raise RuntimeError(f"Gate 2 paid execution found untracked runtime code: {rendered}")


class Gate2ProviderGuard:
    """Re-authenticate committed authority and current runtime immediately before dispatch."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo.resolve()
        self.authority, self.authority_commit_sha = load_execution_authority(self.repo)

    def revalidate_before_provider(self, *, local_only: bool = False) -> None:
        # The full deterministic universe reconstruction happens once in __init__.  Repeating
        # it at every Tinker turn would rescan 15,196 candidates.  The last-mile guard instead
        # authenticates the committed authority bytes, every committed runtime byte, installed
        # distribution bytes, and the tracked worktree immediately before dispatch.
        authority_payload = _assert_path_at_commit(
            self.repo, self.authority_commit_sha, AUTHORITY_PATH
        )
        authority = validate_canonical_bytes(authority_payload, Gate2ExecutionAuthority)
        coverage_payload = _assert_path_at_commit(
            self.repo, self.authority_commit_sha, PAIRWISE_COVERAGE_PATH
        )
        if (
            authority != self.authority
            or sha256_bytes(coverage_payload) != authority.pairwise_coverage_sha256
            or _full_commit(self.repo, "HEAD") != self.authority_commit_sha
        ):
            raise RuntimeError("Gate 2 execution authority moved after guard construction")
        authenticate_runtime_dependency_contract(self.repo, authority.implementation)
        for pin in authority.implementation.dependencies:
            path = self.repo / pin.path
            payload = path.read_bytes()
            if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
                raise RuntimeError(f"Gate 2 runtime dependency moved: {pin.path}")
        current_distributions = tuple(
            sorted(
                (
                    _runtime_distribution("claude-agent-sdk"),
                    _runtime_distribution("tinker"),
                    _runtime_distribution("tinker-cookbook"),
                    _runtime_distribution("tokenizers"),
                    _runtime_distribution("transformers"),
                ),
                key=lambda item: item.name,
            )
        )
        if current_distributions != authority.runtime_distributions:
            raise RuntimeError("Gate 2 installed provider runtime moved")
        if build_tokenizer_binding() != authority.tokenizer_binding:
            raise RuntimeError("Gate 2 cached tokenizer or renderer moved")
        if local_only:
            return
        status = _git(self.repo, "status", "--porcelain", "--untracked-files=no").strip()
        if status:
            raise RuntimeError("Gate 2 paid execution requires a clean tracked worktree")
        _assert_no_untracked_runtime_code(self.repo)


@dataclass(frozen=True)
class SpendReservation:
    reservation_id: str
    local_call_id: str
    maximum_cost_usd: Decimal


class Gate2SpendLedger:
    """Prospective exact-decimal cumulative cap with unknown-spend retention."""

    def __init__(self, *, hard_cap_usd: Decimal) -> None:
        if hard_cap_usd <= 0:
            raise ValueError("Gate 2 hard cap must be positive")
        self.hard_cap_usd = Decimal(hard_cap_usd)
        self.actual_known_usd = Decimal("0")
        self.unknown_reserved_usd = Decimal("0")
        self._active: dict[str, SpendReservation] = {}
        self._seen_calls: set[str] = set()
        self._next = 0

    @property
    def worst_case_usd(self) -> Decimal:
        return (
            self.actual_known_usd
            + self.unknown_reserved_usd
            + sum((item.maximum_cost_usd for item in self._active.values()), Decimal("0"))
        )

    def reserve(self, *, local_call_id: str, maximum_cost_usd: Decimal) -> SpendReservation:
        maximum = Decimal(maximum_cost_usd)
        if not local_call_id or local_call_id in self._seen_calls:
            raise ValueError("Gate 2 provider call identity is empty or duplicate")
        if maximum <= 0:
            raise ValueError("Gate 2 provider reservation must be positive")
        if self.worst_case_usd + maximum > self.hard_cap_usd:
            raise ValueError("prospective Gate 2 provider call would breach the hard cap")
        reservation = SpendReservation(
            reservation_id=f"gate2-reservation-{self._next}",
            local_call_id=local_call_id,
            maximum_cost_usd=maximum,
        )
        self._next += 1
        self._active[reservation.reservation_id] = reservation
        self._seen_calls.add(local_call_id)
        return reservation

    def _current(self, reservation: SpendReservation) -> SpendReservation:
        current = self._active.get(reservation.reservation_id)
        if current != reservation:
            raise ValueError("Gate 2 provider reservation is absent or already resolved")
        return current

    def _pop(self, reservation: SpendReservation) -> SpendReservation:
        current = self._current(reservation)
        del self._active[reservation.reservation_id]
        return current

    def commit(self, reservation: SpendReservation, *, actual_cost_usd: Decimal) -> None:
        actual = Decimal(actual_cost_usd)
        current = self._current(reservation)
        if actual < 0 or actual > current.maximum_cost_usd:
            raise ValueError("actual Gate 2 cost exceeds its prospective reservation")
        self._pop(reservation)
        self.actual_known_usd += actual

    def commit_overrun(
        self,
        reservation: SpendReservation,
        *,
        actual_cost_usd: Decimal,
    ) -> None:
        """Record a known provider receipt that violated its prospective reservation."""

        actual = Decimal(actual_cost_usd)
        current = self._current(reservation)
        if actual <= current.maximum_cost_usd:
            raise ValueError("Gate 2 reservation overrun must exceed the frozen maximum")
        self._pop(reservation)
        self.actual_known_usd += actual

    def mark_unknown(self, reservation: SpendReservation) -> None:
        current = self._pop(reservation)
        self.unknown_reserved_usd += current.maximum_cost_usd


def main(argv: list[str] | None = None) -> int:
    """Materialize authority only; this entry point can never call a provider."""

    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write-tool-snapshot", action="store_true")
    action.add_argument("--write-authority", action="store_true")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    if args.write_tool_snapshot:
        payload = write_tool_snapshot(args.repo)
        print(f"wrote {TOOL_SNAPSHOT_PATH}: {sha256_bytes(payload)}")
    else:
        authority = write_execution_authority(args.repo)
        print(canonical_json_bytes(authority).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "AUTHORITY_PATH",
    "DOC_PATH",
    "HARD_CAP_USD",
    "TOOL_SNAPSHOT_PATH",
    "Gate1Evidence",
    "Gate2ExecutionAuthority",
    "Gate2PairwiseCoverageRow",
    "Gate2ProviderGuard",
    "Gate2RetryContract",
    "Gate2ScheduleItem",
    "Gate2SpendLedger",
    "Gate2TokenizerBinding",
    "SpendReservation",
    "authenticate_gate1",
    "build_execution_authority",
    "build_execution_schedule",
    "build_pairwise_coverage_rows",
    "build_tokenizer_binding",
    "build_tool_snapshot_from_database",
    "load_execution_authority",
    "load_tool_snapshot",
    "load_frozen_candidates",
    "validate_tool_snapshot_payload",
    "write_execution_authority",
    "write_tool_snapshot",
]
