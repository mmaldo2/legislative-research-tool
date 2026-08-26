"""Prospective U8B top-up selector, one-shot materializer, and strict verifier."""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import zipfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import psycopg2
from pydantic import Field, model_validator

from lab.experiments.arm_registry import adapter
from lab.experiments.lift_instances import (
    TEMPLATE_LIFT_COVOTING,
    TEMPLATE_LIFT_PAIRWISE2,
    TEMPLATE_LIFT_PARTY,
    generate_lift_covoting,
    generate_lift_pairwise2,
    generate_lift_party_at_vote,
)
from lab.experiments.round5_corpus_run import (
    _TEACHER_STEER,
    ADAPTER_ID,
    TEACHER_MODEL,
)
from lab.harness import get_db_url
from lab.harness_frame import SCAFFOLD_PSGC_V1
from lab.solvers import _AGENT_SYSTEM_PROMPT, SUBMIT_SCHEMAS, TEMPLATE_TOOLS

from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .experiment_spec import (
    RuntimeDependencyContract,
    RuntimeDependencyPin,
    authenticate_runtime_dependency_contract,
    build_runtime_dependency_contract,
)
from .models import AuthorityModel
from .store import atomic_write
from .u8b_candidate_readiness_v2 import SPEC_PATH as READINESS_PATH
from .u8b_candidate_readiness_v2 import load_prereg
from .u8b_checkpoint_selection_finalize import (
    _build_exposure_index,
    _extract_exposure_axes,
    _jsonable,
    _semantic_tuple,
)
from .u8b_selection_algorithm import (
    ExposureIndex,
    SelectionCandidate,
    evaluate_candidate,
)
from .u8b_v3_source_census_correction import load_fully_verified_v3

DOC_PATH = "docs/plans/2026-07-18-u8b-topup-selection-authority.md"
MODULE_PATH = "lab/qualification/u8b_topup_selection.py"
AUTHORITY_PATH = "lab/qualification/specs/u8b_topup_selection_authority.json"
FREEZE_PATH = "lab/qualification/specs/u8b_topup_identity_freeze.json"
ARCHIVE_PATH = "lab/qualification/portable/u8b_topup_identity_freeze_v1.zip"
V3_ARCHIVE_PATH = "lab/qualification/portable/u8b_checkpoint_selection_v3.zip"
R4SFT_RECORD_PATH = "lab/runs/sft_r4sft0.json"
FINAL_TRAINING_CORPUS_PATH = "lab/runs/corpus_u8b_corrected_v2.jsonl"

SEED = 20_260_718
ALGORITHM_VERSION = "u8b-topup-hash-min/v1"
SPLIT = "dev"
TRAIN_SPLIT = "train"
TWIN_DESIGN = "legacy"
SUPPORT_REQUESTS = (
    ("lift_covoting", 400),
    ("lift_pairwise2", 200),
    ("lift_party_at_vote", 100),
)
TARGETS = (
    ("covoting_answerable", 6),
    ("covoting_crossbody_empty", 74),
    ("pairwise2_answerable", 38),
    ("pairwise2_refusal", 10),
    ("party_at_vote_control", 20),
    ("party_at_vote_switcher", 11),
    ("party_at_vote_refusal", 3),
)
ARCHIVE_MEMBERS = (
    "source_snapshot.jsonl",
    "support_candidates.jsonl",
    "decisions.jsonl",
    "selected_identities.jsonl",
    "manifest.json",
)
_MEMBER_RE = re.compile(r"^[A-Z]\d{6}$")


def _jsonl(rows: list[Any]) -> bytes:
    buffer = io.BytesIO()
    for row in rows:
        buffer.write(canonical_json_bytes(_jsonable(row)))
        buffer.write(b"\n")
    return buffer.getvalue()


class TopupImplementationClosure(AuthorityModel):
    implementation_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    implementation_tree_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    dependencies: tuple[RuntimeDependencyPin, ...]
    dependency_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> TopupImplementationClosure:
        paths = tuple(item.path for item in self.dependencies)
        if not paths or paths != tuple(sorted(set(paths))):
            raise ValueError("top-up implementation closure is incomplete or unordered")
        if self.dependency_set_sha256 != sha256_digest(self.dependencies):
            raise ValueError("top-up implementation dependency digest differs")
        return self


class SourceCount(AuthorityModel):
    source_type: str
    rows: int = Field(gt=0)


class TemplatePolicy(AuthorityModel):
    template_id: str
    generating_policy_kind: Literal["teacher", "self-distill"]
    generating_policy_identity: str
    base_model: str | None = None
    adapter_path: str | None = None
    backend: Literal["agent-sdk", "open-model-solver"]
    surface: Literal["ours"] = "ours"
    max_turns: Literal[20] = 20
    timeout_seconds: Literal[600] = 600
    context_limit: int | None = None
    max_new_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    tools: tuple[str, ...]
    submit_schema_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    system_prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _coherent(self) -> TemplatePolicy:
        decoding = (self.context_limit, self.max_new_tokens, self.temperature, self.top_p)
        if self.generating_policy_kind == "teacher":
            if self.backend != "agent-sdk" or any(value is not None for value in decoding):
                raise ValueError("teacher policy has self-distill-only settings")
            if self.base_model is not None or self.adapter_path is not None:
                raise ValueError("teacher policy has adapter settings")
        elif (
            self.backend != "open-model-solver"
            or self.base_model is None
            or self.adapter_path is None
            or any(value is None for value in decoding)
        ):
            raise ValueError("self-distill policy closure is incomplete")
        return self


class TopupSelectionAuthority(AuthorityModel):
    schema_version: Literal["u8b-topup-selection-authority/v1"] = "u8b-topup-selection-authority/v1"
    readiness_path: Literal[READINESS_PATH] = READINESS_PATH
    readiness_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    readiness_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_selection_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_selection_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    implementation_closure: TopupImplementationClosure
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_counts: tuple[SourceCount, ...]
    final_training_corpus_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    final_training_corpus_rows: int = Field(gt=0)
    self_distill_source_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prior_exposure_index_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prior_exposure_sources_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_exposure_index_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    seed: Literal[SEED] = SEED
    algorithm_version: Literal[ALGORITHM_VERSION] = ALGORITHM_VERSION
    split: Literal[SPLIT] = SPLIT
    train_split: Literal[TRAIN_SPLIT] = TRAIN_SPLIT
    twin_design: Literal[TWIN_DESIGN] = TWIN_DESIGN
    support_requests: tuple[tuple[str, int], ...] = SUPPORT_REQUESTS
    targets: tuple[tuple[str, int], ...] = TARGETS
    selection_member_overlap_is_hard_veto: Literal[True] = True
    prior_training_member_reuse_is_not_itself_a_veto: Literal[True] = True
    all_nonmember_governed_axes_are_hard_vetoes: Literal[True] = True
    scaffold_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    policies: tuple[TemplatePolicy, ...]
    observed_support_counts_recorded: Literal[False] = False
    identities_materialized: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FROZEN/NO_IDENTITIES/NO_EXTERNAL_CALLS"] = (
        "FROZEN/NO_IDENTITIES/NO_EXTERNAL_CALLS"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> TopupSelectionAuthority:
        if self.support_requests != SUPPORT_REQUESTS or self.targets != TARGETS:
            raise ValueError("top-up support or targets differ")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("top-up selection authority digest differs")
        return self


class TopupDecision(AuthorityModel):
    candidate: SelectionCandidate
    eligible: bool
    prior_exposure_reasons: tuple[str, ...]
    prior_audit_overlaps: tuple[str, ...]
    selection_overlap_reasons: tuple[str, ...]
    selection_audit_overlaps: tuple[str, ...]


class StratumCount(AuthorityModel):
    stratum: str
    support_rows: int = Field(gt=0)
    eligible_rows: int = Field(gt=0)
    selected_rows: int = Field(gt=0)


class TopupFreezeRecord(AuthorityModel):
    schema_version: Literal["u8b-topup-identity-freeze/v1"] = "u8b-topup-identity-freeze/v1"
    authority_path: Literal[AUTHORITY_PATH] = AUTHORITY_PATH
    authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    archive_path: Literal[ARCHIVE_PATH] = ARCHIVE_PATH
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    support_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decisions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_identities_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_rows: Literal[162] = 162
    stratum_counts: tuple[StratumCount, ...]
    deterministic_overlap_reconstruction_passed: Literal[True] = True
    exact_policy_closure_bound: Literal[True] = True
    topup_generation_authorized: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FROZEN/VERIFIED/NO_EXTERNAL_CALLS"] = "FROZEN/VERIFIED/NO_EXTERNAL_CALLS"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> TopupFreezeRecord:
        if tuple((item.stratum, item.selected_rows) for item in self.stratum_counts) != TARGETS:
            raise ValueError("top-up selected stratum accounting differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("top-up freeze digest differs")
        return self


def query_source_snapshot(cur: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cur.execute("SELECT id, name, party FROM people ORDER BY id")
    rows.extend(
        {"source_type": "person", "person_id": pid, "name": name, "party": party}
        for pid, name, party in cur
    )
    cur.execute(
        "SELECT person_id, start_date, end_date, party FROM person_party_spans "
        "ORDER BY person_id, start_date, end_date, party"
    )
    rows.extend(
        {
            "source_type": "party_span",
            "person_id": pid,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "party": party,
        }
        for pid, start, end, party in cur
    )
    cur.execute(
        'SELECT vr.person_id, vr.vote_event_id, vr."option", ve.chamber, ve.vote_date '
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        "WHERE s.identifier='118' ORDER BY vr.person_id, vr.vote_event_id"
    )
    rows.extend(
        {
            "source_type": "bill_linked_118_vote",
            "person_id": pid,
            "vote_event_id": eid,
            "option": option,
            "chamber": chamber,
            "vote_date": vote_date.isoformat() if vote_date else None,
        }
        for pid, eid, option, chamber, vote_date in cur
    )
    cur.execute(
        "SELECT vr.person_id, vr.vote_event_id, ve.vote_date "
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "WHERE vr.person_id IN (SELECT person_id FROM person_party_spans "
        "GROUP BY person_id HAVING COUNT(DISTINCT party)>1) AND ve.vote_date IS NOT NULL "
        "ORDER BY vr.person_id, ve.vote_date, vr.vote_event_id"
    )
    rows.extend(
        {
            "source_type": "switcher_vote_date",
            "person_id": pid,
            "vote_event_id": eid,
            "vote_date": vote_date.isoformat(),
        }
        for pid, eid, vote_date in cur
    )
    return rows


def _source_counts(rows: list[dict[str, Any]]) -> tuple[SourceCount, ...]:
    counts = Counter(str(row["source_type"]) for row in rows)
    return tuple(SourceCount(source_type=key, rows=value) for key, value in sorted(counts.items()))


def _implementation_commit(repo: Path) -> str:
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", MODULE_PATH],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("top-up selector implementation is not committed")
    for path in (DOC_PATH, MODULE_PATH):
        committed = subprocess.run(
            ["git", "show", f"{commit}:{path}"], cwd=repo, check=True, capture_output=True
        ).stdout
        if committed != (repo / path).read_bytes():
            raise ValueError(f"top-up selector implementation differs from commit: {path}")
    return commit


def _implementation_closure(repo: Path) -> TopupImplementationClosure:
    contract = build_runtime_dependency_contract(repo, _implementation_commit(repo))
    return TopupImplementationClosure(
        implementation_commit_sha=contract.implementation_commit_sha,
        implementation_tree_sha=contract.implementation_tree_sha,
        dependencies=contract.dependencies,
        dependency_set_sha256=contract.dependency_set_sha256,
    )


def _authenticate_implementation_closure(repo: Path, closure: TopupImplementationClosure) -> None:
    contract = RuntimeDependencyContract(
        implementation_commit_sha=closure.implementation_commit_sha,
        implementation_tree_sha=closure.implementation_tree_sha,
        dependencies=closure.dependencies,
        dependency_set_sha256=closure.dependency_set_sha256,
    )
    authenticate_runtime_dependency_contract(repo, contract)


def _exposure_index_sha256(index: ExposureIndex) -> str:
    payload = {
        name: sorted(getattr(index, name))
        for name in ExposureIndex.model_fields
        if name != "schema_version"
    }
    return sha256_digest(payload)


def _policy_contracts() -> tuple[TemplatePolicy, ...]:
    registered = adapter(ADAPTER_ID)
    return (
        TemplatePolicy(
            template_id=TEMPLATE_LIFT_COVOTING,
            generating_policy_kind="teacher",
            generating_policy_identity=TEACHER_MODEL,
            backend="agent-sdk",
            tools=tuple(TEMPLATE_TOOLS[TEMPLATE_LIFT_COVOTING]),
            submit_schema_sha256=sha256_digest(SUBMIT_SCHEMAS[TEMPLATE_LIFT_COVOTING]),
            system_prompt_sha256=sha256_bytes(
                (_AGENT_SYSTEM_PROMPT + _TEACHER_STEER).encode("utf-8")
            ),
        ),
        TemplatePolicy(
            template_id=TEMPLATE_LIFT_PAIRWISE2,
            generating_policy_kind="teacher",
            generating_policy_identity=TEACHER_MODEL,
            backend="agent-sdk",
            tools=tuple(TEMPLATE_TOOLS[TEMPLATE_LIFT_PAIRWISE2]),
            submit_schema_sha256=sha256_digest(SUBMIT_SCHEMAS[TEMPLATE_LIFT_PAIRWISE2]),
            system_prompt_sha256=sha256_bytes(
                (_AGENT_SYSTEM_PROMPT + _TEACHER_STEER).encode("utf-8")
            ),
        ),
        TemplatePolicy(
            template_id=TEMPLATE_LIFT_PARTY,
            generating_policy_kind="self-distill",
            generating_policy_identity=ADAPTER_ID,
            base_model=registered["base_model"],
            adapter_path=registered["tinker_path"],
            backend="open-model-solver",
            context_limit=65_536,
            max_new_tokens=2_048,
            temperature=0.7,
            top_p=0.95,
            tools=tuple(TEMPLATE_TOOLS[TEMPLATE_LIFT_PARTY]),
            submit_schema_sha256=sha256_digest(SUBMIT_SCHEMAS[TEMPLATE_LIFT_PARTY]),
            system_prompt_sha256=sha256_bytes(_AGENT_SYSTEM_PROMPT.encode("utf-8")),
        ),
    )


def build_authority(repo: Path) -> TopupSelectionAuthority:
    repo = repo.resolve()
    readiness_bytes = (repo / READINESS_PATH).read_bytes()
    readiness = load_prereg(repo)
    v3_record = load_fully_verified_v3(repo)
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        source_rows = query_source_snapshot(conn.cursor())
        conn.rollback()
    finally:
        conn.close()
    source_payload = _jsonl(source_rows)
    prior_index, prior_sources = _prior_index_without_member_veto(repo)
    selected_index = _selected_index(repo)
    final_training_payload = (repo / FINAL_TRAINING_CORPUS_PATH).read_bytes()
    scaffold = asdict(SCAFFOLD_PSGC_V1)
    values = {
        "readiness_sha256": sha256_bytes(readiness_bytes),
        "readiness_record_sha256": readiness.record_sha256,
        "v3_selection_record_sha256": v3_record.record_sha256,
        "v3_selection_archive_sha256": sha256_bytes((repo / V3_ARCHIVE_PATH).read_bytes()),
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "implementation_closure": _implementation_closure(repo),
        "source_snapshot_sha256": sha256_bytes(source_payload),
        "source_counts": _source_counts(source_rows),
        "final_training_corpus_sha256": sha256_bytes(final_training_payload),
        "final_training_corpus_rows": sum(
            bool(line.strip()) for line in final_training_payload.splitlines()
        ),
        "self_distill_source_record_sha256": sha256_bytes(
            (repo / R4SFT_RECORD_PATH).read_bytes()
        ),
        "prior_exposure_index_sha256": _exposure_index_sha256(prior_index),
        "prior_exposure_sources_sha256": sha256_digest(prior_sources),
        "selected_exposure_index_sha256": _exposure_index_sha256(selected_index),
        "scaffold_sha256": sha256_digest(scaffold),
        "policies": _policy_contracts(),
    }
    draft = TopupSelectionAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return TopupSelectionAuthority(**payload, record_sha256=sha256_digest(payload))


def _authority_commit(repo: Path, authority: TopupSelectionAuthority) -> str:
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", AUTHORITY_PATH],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("top-up selection authority is not committed")
    committed = subprocess.run(
        ["git", "show", f"{commit}:{AUTHORITY_PATH}"],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout
    if committed != (repo / AUTHORITY_PATH).read_bytes():
        raise ValueError("top-up selection authority differs from its commit")
    implementation_commit = authority.implementation_closure.implementation_commit_sha
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", implementation_commit, commit],
        cwd=repo,
        check=False,
    )
    if ancestor.returncode != 0 or implementation_commit == commit:
        raise ValueError("top-up authority does not postdate its implementation commit")
    _authenticate_implementation_closure(repo, authority.implementation_closure)
    return commit


def _instance_row(instance: Any) -> dict[str, Any]:
    return _jsonable(asdict(instance))


def _stratum(row: dict[str, Any]) -> str | None:
    template = row["template_id"]
    params = row["params"]
    if template == TEMPLATE_LIFT_COVOTING:
        kind = params.get("kind")
        return {
            "answerable": "covoting_answerable",
            "crossbody_empty": "covoting_crossbody_empty",
        }.get(kind)
    if template == TEMPLATE_LIFT_PAIRWISE2:
        return "pairwise2_refusal" if row["is_refusal"] else "pairwise2_answerable"
    if template == TEMPLATE_LIFT_PARTY:
        return {
            "control": "party_at_vote_control",
            "switcher": "party_at_vote_switcher",
            "refusal": "party_at_vote_refusal",
        }.get(params.get("kind"))
    return None


def _real_members(params: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        str(params[key])
        for key in ("person_id", "person_a", "person_b")
        if isinstance(params.get(key), str) and _MEMBER_RE.fullmatch(str(params[key]))
    )


def _candidate(row: dict[str, Any], stratum: str, source_sha256: str) -> SelectionCandidate:
    identity = {
        "stratum": stratum,
        "template_id": row["template_id"],
        "params": row["params"],
        "prompt": row["prompt"],
        "gold": row["gold"],
        "grader": row["grader"],
        "is_refusal": row["is_refusal"],
    }
    candidate_id = sha256_digest(identity)
    authoritative = {**row, "candidate_id": candidate_id}
    axes = _extract_exposure_axes(authoritative, training=False)
    members = _real_members(row["params"])
    return SelectionCandidate(
        candidate_id=candidate_id,
        stratum=stratum,
        template_id=row["template_id"],
        params=row["params"],
        prompt=row["prompt"],
        gold=row["gold"],
        grader=row["grader"],
        is_refusal=row["is_refusal"],
        refusal_reason=row.get("refusal_reason"),
        supervised_target_member_ids=members,
        semantic_entity_tuple=_semantic_tuple(row["template_id"], row["params"], row["is_refusal"]),
        task_specific_target_event_ids=tuple(
            sorted(axes.get("task_specific_target_event_ids", ()))
        ),
        fictional_components=tuple(sorted(axes.get("fictional_components", ()))),
        pair_bound_gold_sha256=next(iter(axes.get("pair_bound_gold_sha256", ())), None),
        ambiguity_candidate_ids=tuple(sorted(axes.get("ambiguity_candidate_ids", ()))),
        refusal_target_identity=next(iter(axes.get("refusal_target_identities", ())), None),
        determining_evidence_sha256=sha256_digest(
            {"source_snapshot_sha256": source_sha256, "candidate": identity}
        ),
    )


def _selected_index(repo: Path) -> ExposureIndex:
    load_fully_verified_v3(repo)
    with zipfile.ZipFile(repo / V3_ARCHIVE_PATH) as archive:
        selected = [
            SelectionCandidate.model_validate_json(line)
            for line in archive.read("selected_cases.jsonl").splitlines()
        ]
    sets = {name: set() for name in ExposureIndex.model_fields if name != "schema_version"}
    for candidate in selected:
        derived_members = _real_members(candidate.params)
        if tuple(sorted(candidate.supervised_target_member_ids)) != tuple(sorted(derived_members)):
            raise ValueError(
                f"selected-case supervised member declaration differs: {candidate.candidate_id}"
            )
        sets["training_target_members"].update(derived_members)
        sets["candidate_ids"].add(candidate.candidate_id)
        axes = _extract_exposure_axes(candidate.model_dump(mode="json"), training=False)
        for name, values in axes.items():
            if name in sets:
                sets[name].update(values)
        sets["semantic_entity_tuples"].add(
            json.dumps(candidate.semantic_entity_tuple, ensure_ascii=False, separators=(",", ":"))
        )
        if candidate.pair_bound_gold_sha256:
            sets["pair_bound_gold_sha256"].add(candidate.pair_bound_gold_sha256)
        sets["ambiguity_candidate_ids"].update(candidate.ambiguity_candidate_ids)
        sets["fictional_components"].update(candidate.fictional_components)
        sets["task_specific_target_event_ids"].update(candidate.task_specific_target_event_ids)
        if candidate.refusal_target_identity:
            sets["refusal_target_identities"].add(candidate.refusal_target_identity)
    return ExposureIndex(**sets)


def _prior_index_without_member_veto(repo: Path) -> tuple[ExposureIndex, dict[str, Any]]:
    index, metadata = _build_exposure_index(repo)
    values = {
        name: set(getattr(index, name))
        for name in ExposureIndex.model_fields
        if name != "schema_version"
    }
    payload = (repo / FINAL_TRAINING_CORPUS_PATH).read_bytes()
    rows = 0
    for line in payload.splitlines():
        if not line.strip():
            continue
        rows += 1
        for axis, additions in _extract_exposure_axes(json.loads(line), training=True).items():
            if axis in values:
                values[axis].update(additions)
    values["historical_member_mentions"].update(values["training_target_members"])
    values["training_target_members"] = set()
    metadata = {
        **metadata,
        "final_training_corpus": {
            "path": FINAL_TRAINING_CORPUS_PATH,
            "sha256": sha256_bytes(payload),
            "row_count": rows,
            "role": "final_authenticated_training_member_reuse_audit_only",
        },
    }
    return ExposureIndex(**values), metadata


def _support(conn: Any, source_sha256: str) -> list[SelectionCandidate]:
    precomputed = SimpleNamespace(completed_congresses={"118"})
    generators = {
        "lift_covoting": generate_lift_covoting,
        "lift_pairwise2": generate_lift_pairwise2,
        "lift_party_at_vote": generate_lift_party_at_vote,
    }
    instances = []
    for name, requested in SUPPORT_REQUESTS:
        instances.extend(
            generators[name](
                conn,
                requested,
                SEED,
                precomputed,
                split=SPLIT,
                train_split=TRAIN_SPLIT,
                twin_design=TWIN_DESIGN,
            )
        )
    candidates = []
    for instance in instances:
        row = _instance_row(instance)
        stratum = _stratum(row)
        if stratum is not None:
            candidates.append(_candidate(row, stratum, source_sha256))
    ids = [item.candidate_id for item in candidates]
    if len(ids) != len(set(ids)):
        raise ValueError("top-up support contains duplicate candidate identities")
    return sorted(candidates, key=lambda item: (item.stratum, item.candidate_id))


def _decisions(repo: Path, support: list[SelectionCandidate]) -> list[TopupDecision]:
    prior, _metadata = _prior_index_without_member_veto(repo)
    selected = _selected_index(repo)
    decisions = []
    for candidate in support:
        prior_result = evaluate_candidate(candidate, prior)
        selection_result = evaluate_candidate(candidate, selected)
        decisions.append(
            TopupDecision(
                candidate=candidate,
                eligible=prior_result.eligible and selection_result.eligible,
                prior_exposure_reasons=prior_result.rejection_reasons,
                prior_audit_overlaps=prior_result.audit_overlaps,
                selection_overlap_reasons=selection_result.rejection_reasons,
                selection_audit_overlaps=selection_result.audit_overlaps,
            )
        )
    return decisions


def _selection_key(candidate: SelectionCandidate) -> tuple[str, str]:
    return (
        sha256_digest(
            {
                "algorithm_version": ALGORITHM_VERSION,
                "seed": SEED,
                "stratum": candidate.stratum,
                "candidate_id": candidate.candidate_id,
            }
        ),
        candidate.candidate_id,
    )


def select_topups(decisions: list[TopupDecision]) -> list[SelectionCandidate]:
    selected: list[SelectionCandidate] = []
    for stratum, target in TARGETS:
        eligible = sorted(
            (
                item.candidate
                for item in decisions
                if item.eligible and item.candidate.stratum == stratum
            ),
            key=_selection_key,
        )
        if len(eligible) < target:
            raise ValueError(
                f"insufficient eligible top-up support for {stratum}: {len(eligible)} < {target}"
            )
        selected.extend(eligible[:target])
    return selected


def _write_archive(path: Path, members: dict[str, bytes]) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in ARCHIVE_MEMBERS:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(
                info, members[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9
            )
    atomic_write(path, buffer.getvalue())


def _materialize(
    repo: Path,
) -> tuple[TopupSelectionAuthority, str, dict[str, bytes], tuple[StratumCount, ...]]:
    authority_bytes = (repo / AUTHORITY_PATH).read_bytes()
    authority = validate_canonical_bytes(authority_bytes, TopupSelectionAuthority)
    if build_authority(repo) != authority:
        raise ValueError("top-up selection authority does not rebuild")
    commit = _authority_commit(repo, authority)
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        source_rows = query_source_snapshot(conn.cursor())
        source_payload = _jsonl(source_rows)
        if sha256_bytes(source_payload) != authority.source_snapshot_sha256:
            raise ValueError("top-up source snapshot differs from authority")
        support = _support(conn, authority.source_snapshot_sha256)
        conn.rollback()
    finally:
        conn.close()
    decisions = _decisions(repo, support)
    selected = select_topups(decisions)
    support_payload = _jsonl([item.model_dump(mode="json") for item in support])
    decision_payload = _jsonl([item.model_dump(mode="json") for item in decisions])
    selected_payload = _jsonl([item.model_dump(mode="json") for item in selected])
    counts = tuple(
        StratumCount(
            stratum=stratum,
            support_rows=sum(item.stratum == stratum for item in support),
            eligible_rows=sum(
                item.eligible and item.candidate.stratum == stratum for item in decisions
            ),
            selected_rows=target,
        )
        for stratum, target in TARGETS
    )
    manifest = {
        "schema_version": "u8b-topup-identity-freeze-portable/v1",
        "authority_commit_sha": commit,
        "authority_record_sha256": authority.record_sha256,
        "source_snapshot_sha256": sha256_bytes(source_payload),
        "support_sha256": sha256_bytes(support_payload),
        "decisions_sha256": sha256_bytes(decision_payload),
        "selected_identities_sha256": sha256_bytes(selected_payload),
        "stratum_counts": [item.model_dump(mode="json") for item in counts],
        "provider_calls": 0,
        "model_calls": 0,
        "training_calls": 0,
        "actual_cost_usd": "0.00",
    }
    members = {
        "source_snapshot.jsonl": source_payload,
        "support_candidates.jsonl": support_payload,
        "decisions.jsonl": decision_payload,
        "selected_identities.jsonl": selected_payload,
        "manifest.json": canonical_json_bytes(manifest),
    }
    return authority, commit, members, counts


def build_freeze(repo: Path) -> TopupFreezeRecord:
    repo = repo.resolve()
    if any((repo / path).exists() for path in (FREEZE_PATH, ARCHIVE_PATH)):
        raise ValueError("top-up freeze outputs already exist; one-shot build refuses overwrite")
    authority, commit, members, counts = _materialize(repo)
    _write_archive(repo / ARCHIVE_PATH, members)
    values = {
        "authority_sha256": sha256_bytes((repo / AUTHORITY_PATH).read_bytes()),
        "authority_record_sha256": authority.record_sha256,
        "authority_commit_sha": commit,
        "archive_sha256": sha256_bytes((repo / ARCHIVE_PATH).read_bytes()),
        "source_snapshot_sha256": sha256_bytes(members["source_snapshot.jsonl"]),
        "support_sha256": sha256_bytes(members["support_candidates.jsonl"]),
        "decisions_sha256": sha256_bytes(members["decisions.jsonl"]),
        "selected_identities_sha256": sha256_bytes(members["selected_identities.jsonl"]),
        "stratum_counts": counts,
    }
    draft = TopupFreezeRecord.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    record = TopupFreezeRecord(**payload, record_sha256=sha256_digest(payload))
    atomic_write(repo / FREEZE_PATH, canonical_json_bytes(record))
    return record


def load_verified_freeze(repo: Path) -> TopupFreezeRecord:
    repo = repo.resolve()
    record_bytes = (repo / FREEZE_PATH).read_bytes()
    record = validate_canonical_bytes(record_bytes, TopupFreezeRecord)
    authority, commit, expected_members, counts = _materialize(repo)
    if commit != record.authority_commit_sha:
        raise ValueError("top-up freeze authority commit differs")
    archive_bytes = (repo / ARCHIVE_PATH).read_bytes()
    if sha256_bytes(archive_bytes) != record.archive_sha256:
        raise ValueError("top-up freeze archive differs")
    with zipfile.ZipFile(repo / ARCHIVE_PATH) as archive:
        if tuple(sorted(archive.namelist())) != tuple(sorted(ARCHIVE_MEMBERS)):
            raise ValueError("top-up freeze archive member set differs")
        actual_members = {name: archive.read(name) for name in ARCHIVE_MEMBERS}
    if actual_members != expected_members:
        raise ValueError("top-up freeze archive differs from deterministic reconstruction")
    expected_values = {
        "authority_sha256": sha256_bytes((repo / AUTHORITY_PATH).read_bytes()),
        "authority_record_sha256": authority.record_sha256,
        "authority_commit_sha": commit,
        "archive_sha256": sha256_bytes(archive_bytes),
        "source_snapshot_sha256": sha256_bytes(actual_members["source_snapshot.jsonl"]),
        "support_sha256": sha256_bytes(actual_members["support_candidates.jsonl"]),
        "decisions_sha256": sha256_bytes(actual_members["decisions.jsonl"]),
        "selected_identities_sha256": sha256_bytes(actual_members["selected_identities.jsonl"]),
        "stratum_counts": counts,
    }
    draft = TopupFreezeRecord.model_construct(**expected_values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    expected_record = TopupFreezeRecord(**payload, record_sha256=sha256_digest(payload))
    if record != expected_record:
        raise ValueError("top-up freeze record differs from reconstruction")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--authority", action="store_true")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if sum((args.authority, args.build, args.verify)) != 1:
        parser.error("choose exactly one of --authority, --build, or --verify")
    if args.authority:
        record = build_authority(args.repo)
        atomic_write(args.repo / AUTHORITY_PATH, canonical_json_bytes(record))
        print(f"wrote {AUTHORITY_PATH}: {record.record_sha256}")
    elif args.build:
        record = build_freeze(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    else:
        record = load_verified_freeze(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ALGORITHM_VERSION",
    "AUTHORITY_PATH",
    "FREEZE_PATH",
    "TARGETS",
    "TopupDecision",
    "TopupSelectionAuthority",
    "build_authority",
    "build_freeze",
    "load_verified_freeze",
    "select_topups",
]
