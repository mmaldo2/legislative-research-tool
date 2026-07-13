"""Append-only U4r1 production-preflight authority over the corrected U3 successor."""

from __future__ import annotations

import ast
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import field_validator, model_validator

from lab.graders import REFUSAL

from .build_u4 import _assert_trace_matches_frozen_source, _tool_schemas
from .canonical import sha256_bytes
from .models import ArtifactRef, AuthorityModel, ExecutionMode
from .oracle import LabPublicExecutor, build_oracle_input, run_pairwise_oracle
from .source_snapshot import (
    CandidateDisposition,
    NamedArtifactRef,
    SourceSnapshotManifest,
    canonical_document_bytes,
    load_source_snapshot,
)
from .store import LocalAuthorityStore
from .u3_successor import (
    AMBIGUITY_CLASS,
    ANSWERABLE_CLASS,
    SuccessorCandidateLedger,
    _pair_gold,
    _render_prompt,
    regenerate_successor_items,
)
from .u4_evidence import (
    PUBLIC_PREFLIGHT_BLOCKER,
    U4_FROZEN_BUDGET,
    U4_PRODUCTION_SYMBOLS,
    U4_PROHIBITED_ORACLE_IMPORTS,
    ProductionExecutorBinding,
)
from .verify_u3_successor import (
    restore_portable_bundle as restore_u3_successor_bundle,
)
from .verify_u3_successor import (
    verify_u3_successor_evidence_root,
)

TASK_ID = "lift.pairwise2_118house"
PROFILE_PATH = "lab/qualification/specs/phase1_pairwise2_u4r1_profile.json"
SUCCESSOR_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u4r1_draft.json"
SUCCESSOR_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u4r1_draft.zip"
U3_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u3r1_draft.json"
U3_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip"

U4_SUCCESSOR_DEPENDENCY_PATHS = tuple(
    sorted(
        (
            "lab/graders.py",
            "lab/qualification/build_u4.py",
            "lab/qualification/build_u4_successor.py",
            "lab/qualification/canonical.py",
            "lab/qualification/models.py",
            "lab/qualification/oracle.py",
            "lab/qualification/source_snapshot.py",
            "lab/qualification/store.py",
            "lab/qualification/u3_successor.py",
            "lab/qualification/u4_evidence.py",
            "lab/qualification/u4_successor.py",
            "lab/qualification/verify_u3_successor.py",
            "lab/qualification/verify_u4.py",
            "lab/qualification/verify_u4_successor.py",
            "lab/solvers.py",
            "src/api/chat.py",
            "src/config.py",
            "src/database.py",
            "src/llm/tools.py",
            "src/models/bill.py",
            "src/models/person.py",
            "src/models/session.py",
            "src/models/vote.py",
            "tests/test_lab/test_qualification_u4_successor.py",
        )
    )
)


class U4SuccessorError(ValueError):
    pass


def _commit_sha(value: str, label: str) -> str:
    if len(value) != 40 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase Git object SHA")
    return value


def _sha256(value: str, label: str) -> str:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


class U4SuccessorProfile(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u4-successor-profile/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    implementation_commit_sha: str
    u3_evidence_commit_sha: str
    u3_root_path: Literal["lab/qualification/registry/phase1_pairwise2_u3r1_draft.json"]
    u3_bundle_path: Literal["lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip"]
    u3_root_sha256: str
    u3_bundle_sha256: str
    u3_manifest_sha256: str
    selected_answerable_population: Literal[30]
    heldout_answerable_population: Literal[23]
    selected_ambiguity_population: Literal[7]
    resolved_u3_blocker: Literal["production_public_tool_preflight_missing"]
    retained_blockers: tuple[str, ...]
    execution_mode: Literal["qualification_only"]
    analysis_only: Literal[True]
    claim_eligible: Literal[False]

    @field_validator("implementation_commit_sha", "u3_evidence_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit_sha(value, "profile commit identity")

    @field_validator("u3_root_sha256", "u3_bundle_sha256", "u3_manifest_sha256")
    @classmethod
    def _digests(cls, value: str):
        return _sha256(value, "profile artifact identity")

    @model_validator(mode="after")
    def _scope(self):
        expected = (
            "external_adapter_lineage_completeness_unverified",
            "independent_reviewer_approvals_missing",
        )
        if self.retained_blockers != expected:
            raise ValueError("U4 successor retained blockers differ from its exact scope")
        return self


class U4SuccessorDependencyInventory(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u4-successor-dependencies/v1"]
    implementation_commit_sha: str
    files: tuple[NamedArtifactRef, ...]
    production_symbols: tuple[str, ...]
    prohibited_oracle_imports: tuple[str, ...]

    @field_validator("implementation_commit_sha")
    @classmethod
    def _implementation(cls, value: str):
        return _commit_sha(value, "implementation_commit_sha")

    @model_validator(mode="after")
    def _exact(self):
        if tuple(item.name for item in self.files) != U4_SUCCESSOR_DEPENDENCY_PATHS:
            raise ValueError("U4 successor dependency paths are partial, expanded, or reordered")
        if self.production_symbols != U4_PRODUCTION_SYMBOLS:
            raise ValueError("U4 successor production-symbol policy is substituted")
        if self.prohibited_oracle_imports != U4_PROHIBITED_ORACLE_IMPORTS:
            raise ValueError("U4 successor prohibited-import policy is substituted")
        return self


class U4SuccessorOracleContract(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u4-successor-oracle-contract/v1"]
    public_input_keys: tuple[str, str, str] = ("budget", "prompt", "tool_schemas")
    tool_schemas: tuple[dict[str, Any], ...]
    budget: dict[str, int]
    selected_answerable_population: Literal[30]
    heldout_answerable_population: Literal[23]
    selected_ambiguity_population: Literal[7]
    gold_comparison_stage: Literal["after_trace_cas_publish"] = "after_trace_cas_publish"
    production_executor_required: Literal[True] = True


class U4SuccessorTraceBinding(AuthorityModel):
    candidate_id: str
    cohort: Literal["selected_answerable", "heldout_answerable", "selected_ambiguity"]
    prompt_sha256: str
    trace: ArtifactRef
    executor_binding: ArtifactRef

    @field_validator("candidate_id", "prompt_sha256")
    @classmethod
    def _identities(cls, value: str):
        return _sha256(value, "trace identity")


class U4SuccessorAssessment(AuthorityModel):
    candidate_id: str
    cohort: Literal["selected_answerable", "heldout_answerable", "selected_ambiguity"]
    trace_sha256: str
    expected_answer: dict[str, int] | None = None
    observed_answer: dict[str, int] | None = None
    expected_refusal_reason: str | None = None
    observed_refusal_reason: str | None = None
    passed: bool

    @field_validator("candidate_id", "trace_sha256")
    @classmethod
    def _identities(cls, value: str):
        return _sha256(value, "assessment identity")

    @model_validator(mode="after")
    def _verdict(self):
        if self.cohort == "selected_ambiguity":
            actual = (
                self.expected_answer is None
                and self.observed_answer is None
                and self.expected_refusal_reason == "person_ambiguous"
                and self.observed_refusal_reason == "person_ambiguous"
            )
        else:
            keys = {"agreements", "shared_events"}
            actual = (
                self.expected_refusal_reason is None
                and self.observed_refusal_reason is None
                and isinstance(self.expected_answer, dict)
                and isinstance(self.observed_answer, dict)
                and set(self.expected_answer) == keys
                and self.expected_answer == self.observed_answer
            )
        if self.passed != actual:
            raise ValueError("U4 successor assessment verdict differs from its typed evidence")
        return self


class U4SuccessorAssessmentSet(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u4-successor-assessments/v1"]
    items: tuple[U4SuccessorAssessment, ...]
    passed: Literal[True]

    @model_validator(mode="after")
    def _population(self):
        ids = tuple(item.candidate_id for item in self.items)
        counts = {
            cohort: sum(item.cohort == cohort for item in self.items)
            for cohort in (
                "selected_answerable",
                "heldout_answerable",
                "selected_ambiguity",
            )
        }
        if (
            ids != tuple(sorted(set(ids)))
            or counts
            != {
                "selected_answerable": 30,
                "heldout_answerable": 23,
                "selected_ambiguity": 7,
            }
            or not all(item.passed for item in self.items)
        ):
            raise ValueError("U4 successor assessment population or verdict is not exact")
        return self


class U4SuccessorEvidenceManifest(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u4-successor-evidence/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    profile_commit_sha: str
    implementation_commit_sha: str
    profile: ArtifactRef
    dependency_inventory: ArtifactRef
    u3_evidence_commit_sha: str
    u3_root_sha256: str
    u3_bundle_sha256: str
    u3_manifest_sha256: str
    u3_root: ArtifactRef
    u3_bundle: ArtifactRef
    oracle_contract: ArtifactRef
    trace_bindings: tuple[U4SuccessorTraceBinding, ...]
    assessments: ArtifactRef
    preflight_passed: Literal[True]
    resolved_u3_blockers: tuple[str, ...]
    blockers: tuple[str, ...]
    qualification_state: Literal["draft"]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("profile_commit_sha", "implementation_commit_sha", "u3_evidence_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit_sha(value, "manifest commit identity")

    @field_validator("u3_root_sha256", "u3_bundle_sha256", "u3_manifest_sha256")
    @classmethod
    def _digests(cls, value: str):
        return _sha256(value, "manifest predecessor identity")

    @model_validator(mode="after")
    def _scope(self):
        if self.u3_root.sha256 != self.u3_root_sha256:
            raise ValueError("embedded U3 successor root differs from its pinned identity")
        if self.u3_bundle.sha256 != self.u3_bundle_sha256:
            raise ValueError("embedded U3 successor bundle differs from its pinned identity")
        ids = tuple(item.candidate_id for item in self.trace_bindings)
        counts = {
            cohort: sum(item.cohort == cohort for item in self.trace_bindings)
            for cohort in (
                "selected_answerable",
                "heldout_answerable",
                "selected_ambiguity",
            )
        }
        if ids != tuple(sorted(set(ids))) or counts != {
            "selected_answerable": 30,
            "heldout_answerable": 23,
            "selected_ambiguity": 7,
        }:
            raise ValueError("U4 successor trace population is partial or substituted")
        if self.resolved_u3_blockers != (PUBLIC_PREFLIGHT_BLOCKER,):
            raise ValueError("U4 successor may resolve only the production preflight blocker")
        if self.blockers != (
            "external_adapter_lineage_completeness_unverified",
            "independent_reviewer_approvals_missing",
        ):
            raise ValueError("U4 successor blockers differ from its frozen residual scope")
        return self


class U4SuccessorEvidenceRoot(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u4-successor-root/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    evidence_manifest: ArtifactRef
    u3_root_sha256: str
    qualification_state: Literal["draft"]
    blockers: tuple[str, ...]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("u3_root_sha256")
    @classmethod
    def _digest(cls, value: str):
        return _sha256(value, "root predecessor identity")

    @model_validator(mode="after")
    def _scope(self):
        if self.blockers != (
            "external_adapter_lineage_completeness_unverified",
            "independent_reviewer_approvals_missing",
        ):
            raise ValueError("U4 successor root blockers differ from the residual scope")
        return self


@dataclass(frozen=True)
class U4WorkItem:
    candidate_id: str
    cohort: str
    prompt: str
    pair: tuple[str, str] | None
    expected_answer: dict[str, int] | None
    expected_refusal_reason: str | None
    resolved_members: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class BuiltU4SuccessorEvidence:
    root: U4SuccessorEvidenceRoot
    manifest: U4SuccessorEvidenceManifest
    manifest_ref: ArtifactRef


def load_u4_successor_profile(path: Path) -> tuple[U4SuccessorProfile, bytes]:
    payload = path.read_bytes()
    profile = U4SuccessorProfile.model_validate_json(payload)
    if payload != canonical_document_bytes(profile):
        raise U4SuccessorError("U4 successor profile is not canonical")
    return profile, payload


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U4SuccessorError(f"noncanonical {model_type.__name__}")
    return model


def _artifact(store: LocalAuthorityStore, value: Any) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(value))


def _git_show(repo: Path, commit: str, path: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U4SuccessorError(f"cannot read {path} from commit {commit}") from exc


def verify_u4_successor_commit_order(
    repo: Path,
    predecessor_commit: str,
    implementation_commit: str,
    profile_commit: str,
) -> None:
    for commit in (predecessor_commit, implementation_commit, profile_commit):
        _commit_sha(commit, "U4 successor commit")
    try:
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", predecessor_commit, implementation_commit],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", implementation_commit, profile_commit],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", profile_commit, "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U4SuccessorError(
            "U4 successor commit order is not predecessor -> implementation -> profile -> evidence"
        ) from exc


def verify_profile_commit(
    repo: Path, profile_commit: str, profile_bytes: bytes, profile: U4SuccessorProfile
) -> None:
    committed = _git_show(repo, profile_commit, PROFILE_PATH)
    if committed.replace(b"\r\n", b"\n") != profile_bytes.replace(b"\r\n", b"\n"):
        raise U4SuccessorError("U4 successor profile differs from its governing commit")
    verify_u4_successor_commit_order(
        repo,
        profile.u3_evidence_commit_sha,
        profile.implementation_commit_sha,
        profile_commit,
    )


def build_u4_successor_dependency_inventory(
    repo: Path, store: LocalAuthorityStore, implementation_commit: str
) -> U4SuccessorDependencyInventory:
    files = []
    for relative in U4_SUCCESSOR_DEPENDENCY_PATHS:
        committed = _git_show(repo, implementation_commit, relative)
        current = (repo / relative).read_bytes()
        if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
            raise U4SuccessorError(f"U4 successor dependency {relative} differs from commit")
        media_type = "application/json" if Path(relative).suffix == ".json" else "text/x-python"
        files.append(
            NamedArtifactRef(
                name=relative,
                artifact=store.put_bytes(committed, media_type=media_type),
            )
        )
    return U4SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u4-successor-dependencies/v1",
        implementation_commit_sha=implementation_commit,
        files=tuple(files),
        production_symbols=U4_PRODUCTION_SYMBOLS,
        prohibited_oracle_imports=U4_PROHIBITED_ORACLE_IMPORTS,
    )


def verify_u4_successor_dependencies(
    inventory: U4SuccessorDependencyInventory, store: LocalAuthorityStore, repo: Path
) -> None:
    for item in inventory.files:
        committed = _git_show(repo, inventory.implementation_commit_sha, item.name)
        artifact = store.get_bytes(item.artifact)
        try:
            current = (repo / item.name).read_bytes()
        except OSError as exc:
            raise U4SuccessorError(
                f"U4 successor runtime dependency {item.name} is missing"
            ) from exc
        if committed != artifact:
            raise U4SuccessorError(f"U4 successor dependency {item.name} is substituted")
        if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
            raise U4SuccessorError(
                f"U4 successor runtime dependency {item.name} differs from the pinned commit"
            )
    oracle = next(item for item in inventory.files if item.name == "lab/qualification/oracle.py")
    source = store.get_bytes(oracle.artifact).decode("utf-8")
    imports = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    for forbidden in U4_PROHIBITED_ORACLE_IMPORTS:
        if any(name == forbidden or name.startswith(forbidden + ".") for name in imports):
            raise U4SuccessorError(f"oracle imports prohibited dependency {forbidden!r}")


def build_u4_work_items(
    snapshot,
    ledger: SuccessorCandidateLedger,
    selected_items: tuple[dict[str, Any], ...],
    profile: U4SuccessorProfile,
) -> tuple[U4WorkItem, ...]:
    selected_by_id = {item["candidate_id"]: item for item in selected_items}
    work = []
    for entry in ledger.candidates:
        if entry.construction_class == ANSWERABLE_CLASS:
            pair = (entry.entity_tuple[0], entry.entity_tuple[1])
            if entry.disposition == CandidateDisposition.ACCEPTED:
                item = selected_by_id.get(entry.candidate_id)
                if item is None or item["is_refusal"]:
                    raise U4SuccessorError("selected answerable item differs from U3 successor")
                work.append(
                    U4WorkItem(
                        candidate_id=entry.candidate_id,
                        cohort="selected_answerable",
                        prompt=item["prompt"],
                        pair=pair,
                        expected_answer=dict(item["gold"]),
                        expected_refusal_reason=None,
                        resolved_members=(),
                    )
                )
            elif entry.disposition == CandidateDisposition.NOT_SELECTED and entry.valid:
                agreements, shared = _pair_gold(snapshot, *pair)
                work.append(
                    U4WorkItem(
                        candidate_id=entry.candidate_id,
                        cohort="heldout_answerable",
                        prompt=_render_prompt(snapshot, pair),
                        pair=pair,
                        expected_answer={"agreements": agreements, "shared_events": shared},
                        expected_refusal_reason=None,
                        resolved_members=(),
                    )
                )
        elif (
            entry.construction_class == AMBIGUITY_CLASS
            and entry.disposition == CandidateDisposition.ACCEPTED
        ):
            item = selected_by_id.get(entry.candidate_id)
            if item is None or not item["is_refusal"]:
                raise U4SuccessorError("selected ambiguity item differs from U3 successor")
            work.append(
                U4WorkItem(
                    candidate_id=entry.candidate_id,
                    cohort="selected_ambiguity",
                    prompt=item["prompt"],
                    pair=None,
                    expected_answer=None,
                    expected_refusal_reason="person_ambiguous",
                    resolved_members=entry.resolved_members,
                )
            )
    ordered = tuple(sorted(work, key=lambda item: item.candidate_id))
    counts = {
        cohort: sum(item.cohort == cohort for item in ordered)
        for cohort in (
            "selected_answerable",
            "heldout_answerable",
            "selected_ambiguity",
        )
    }
    expected = {
        "selected_answerable": profile.selected_answerable_population,
        "heldout_answerable": profile.heldout_answerable_population,
        "selected_ambiguity": profile.selected_ambiguity_population,
    }
    if counts != expected:
        raise U4SuccessorError(f"U4 successor work population differs: {counts} != {expected}")
    return ordered


def _assert_ambiguity_trace(run, item: U4WorkItem) -> None:
    calls = run.trace.get("calls")
    if not isinstance(calls, list) or [call.get("tool") for call in calls] != [
        "find_people",
        "find_people",
        "submit_answer",
    ]:
        raise U4SuccessorError("ambiguity preflight did not use the exact refusal procedure")
    observed = tuple(
        tuple(sorted(person["person_id"] for person in call["observation"]["people"]))
        for call in calls[:2]
    )
    if observed != item.resolved_members:
        raise U4SuccessorError("public ambiguity resolution differs from the frozen U3 match sets")
    if (
        run.outcome != "refused"
        or run.answer != REFUSAL
        or run.refusal_reason != "person_ambiguous"
        or calls[2].get("arguments") != {"refused": True}
    ):
        raise U4SuccessorError("real ambiguity twin did not produce the exact public refusal")


async def build_u4_successor_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    profile_path: Path,
    profile_commit_sha: str,
    u3_root_path: Path,
    u3_bundle_path: Path,
) -> BuiltU4SuccessorEvidence:
    repo = repo.resolve()
    profile, profile_bytes = load_u4_successor_profile(profile_path)
    verify_profile_commit(repo, profile_commit_sha, profile_bytes, profile)
    inventory = build_u4_successor_dependency_inventory(
        repo, store, profile.implementation_commit_sha
    )
    inventory_ref = _artifact(store, inventory)
    root_bytes, bundle_bytes = u3_root_path.read_bytes(), u3_bundle_path.read_bytes()
    if sha256_bytes(root_bytes) != profile.u3_root_sha256:
        raise U4SuccessorError("local U3 successor root differs from the adopted profile")
    if sha256_bytes(bundle_bytes) != profile.u3_bundle_sha256:
        raise U4SuccessorError("local U3 successor bundle differs from the adopted profile")
    if _git_show(repo, profile.u3_evidence_commit_sha, profile.u3_root_path) != root_bytes:
        raise U4SuccessorError("U3 successor root differs from its evidence commit")
    if _git_show(repo, profile.u3_evidence_commit_sha, profile.u3_bundle_path) != bundle_bytes:
        raise U4SuccessorError("U3 successor bundle differs from its evidence commit")
    u3_root_ref = store.put_bytes(root_bytes)
    u3_bundle_ref = store.put_bytes(bundle_bytes, media_type="application/zip")
    restore_u3_successor_bundle(u3_bundle_path, store)
    u3_root, u3_manifest, selected_items = verify_u3_successor_evidence_root(
        u3_root_path, store, repo=repo
    )
    if u3_root.evidence_manifest.sha256 != profile.u3_manifest_sha256:
        raise U4SuccessorError("U3 successor manifest differs from the adopted profile")
    expected_u3_blockers = tuple(sorted((*profile.retained_blockers, profile.resolved_u3_blocker)))
    if u3_manifest.blockers != expected_u3_blockers:
        raise U4SuccessorError("U3 successor blockers differ from the adopted profile")
    source_manifest = _load_model(store, u3_manifest.source_manifest, SourceSnapshotManifest)
    snapshot = load_source_snapshot(source_manifest, store.get_bytes(u3_manifest.source_snapshot))
    ledger = _load_model(store, u3_manifest.candidate_ledger, SuccessorCandidateLedger)
    if selected_items != regenerate_successor_items(snapshot, ledger):
        raise U4SuccessorError("U3 successor item population does not replay")
    work = build_u4_work_items(snapshot, ledger, selected_items, profile)
    contract = U4SuccessorOracleContract(
        schema_version="phase1-pairwise2-u4-successor-oracle-contract/v1",
        tool_schemas=_tool_schemas(),
        budget=dict(U4_FROZEN_BUDGET),
        selected_answerable_population=profile.selected_answerable_population,
        heldout_answerable_population=profile.heldout_answerable_population,
        selected_ambiguity_population=profile.selected_ambiguity_population,
    )
    contract_ref = _artifact(store, contract)
    bindings, assessments = [], []
    from sqlalchemy import text

    from src.database import async_session_factory

    async with async_session_factory() as db, db.begin():
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        for item in work:
            oracle_input = build_oracle_input(
                item.prompt, list(contract.tool_schemas), dict(contract.budget)
            )
            executor = LabPublicExecutor(db=db, harness=None)
            run = await run_pairwise_oracle(oracle_input, executor)
            trace_ref = store.put_bytes(run.trace_bytes)
            if trace_ref.sha256 != run.trace_digest:
                raise U4SuccessorError("oracle trace CAS identity differs from the sealed trace")
            if item.cohort == "selected_ambiguity":
                _assert_ambiguity_trace(run, item)
                observed_answer = None
                observed_refusal = run.refusal_reason
            else:
                if run.outcome != "answered" or not isinstance(run.answer, dict):
                    raise U4SuccessorError(
                        f"{item.cohort} {item.candidate_id} failed public preflight"
                    )
                assert item.pair is not None and item.expected_answer is not None
                _assert_trace_matches_frozen_source(run.trace, pair=item.pair, snapshot=snapshot)
                observed_answer = dict(run.answer)
                observed_refusal = None
            binding_ref = _artifact(
                store,
                ProductionExecutorBinding(
                    trace_sha256=trace_ref.sha256,
                    oracle_input_sha256=sha256_bytes(oracle_input),
                    oracle_contract=contract_ref,
                    dependency_inventory=inventory_ref,
                ),
            )
            bindings.append(
                U4SuccessorTraceBinding(
                    candidate_id=item.candidate_id,
                    cohort=item.cohort,
                    prompt_sha256=sha256_bytes(item.prompt.encode("utf-8")),
                    trace=trace_ref,
                    executor_binding=binding_ref,
                )
            )
            assessments.append(
                U4SuccessorAssessment(
                    candidate_id=item.candidate_id,
                    cohort=item.cohort,
                    trace_sha256=trace_ref.sha256,
                    expected_answer=item.expected_answer,
                    observed_answer=observed_answer,
                    expected_refusal_reason=item.expected_refusal_reason,
                    observed_refusal_reason=observed_refusal,
                    passed=(
                        observed_answer == item.expected_answer
                        and observed_refusal == item.expected_refusal_reason
                    ),
                )
            )
    bindings = sorted(bindings, key=lambda item: item.candidate_id)
    assessments = sorted(assessments, key=lambda item: item.candidate_id)
    assessment_set = U4SuccessorAssessmentSet(
        schema_version="phase1-pairwise2-u4-successor-assessments/v1",
        items=tuple(assessments),
        passed=True,
    )
    profile_ref = store.put_bytes(profile_bytes)
    manifest = U4SuccessorEvidenceManifest(
        schema_version="phase1-pairwise2-u4-successor-evidence/v1",
        task_id=TASK_ID,
        profile_commit_sha=profile_commit_sha,
        implementation_commit_sha=profile.implementation_commit_sha,
        profile=profile_ref,
        dependency_inventory=inventory_ref,
        u3_evidence_commit_sha=profile.u3_evidence_commit_sha,
        u3_root_sha256=profile.u3_root_sha256,
        u3_bundle_sha256=profile.u3_bundle_sha256,
        u3_manifest_sha256=profile.u3_manifest_sha256,
        u3_root=u3_root_ref,
        u3_bundle=u3_bundle_ref,
        oracle_contract=contract_ref,
        trace_bindings=tuple(bindings),
        assessments=_artifact(store, assessment_set),
        preflight_passed=True,
        resolved_u3_blockers=(PUBLIC_PREFLIGHT_BLOCKER,),
        blockers=profile.retained_blockers,
        qualification_state="draft",
    )
    manifest_ref = _artifact(store, manifest)
    root = U4SuccessorEvidenceRoot(
        schema_version="phase1-pairwise2-u4-successor-root/v1",
        task_id=TASK_ID,
        evidence_manifest=manifest_ref,
        u3_root_sha256=profile.u3_root_sha256,
        qualification_state="draft",
        blockers=profile.retained_blockers,
    )
    return BuiltU4SuccessorEvidence(root=root, manifest=manifest, manifest_ref=manifest_ref)


__all__ = [
    "BuiltU4SuccessorEvidence",
    "PROFILE_PATH",
    "SUCCESSOR_BUNDLE_PATH",
    "SUCCESSOR_ROOT_PATH",
    "U3_BUNDLE_PATH",
    "U3_ROOT_PATH",
    "U4_SUCCESSOR_DEPENDENCY_PATHS",
    "U4SuccessorAssessment",
    "U4SuccessorAssessmentSet",
    "U4SuccessorDependencyInventory",
    "U4SuccessorError",
    "U4SuccessorEvidenceManifest",
    "U4SuccessorEvidenceRoot",
    "U4SuccessorOracleContract",
    "U4SuccessorProfile",
    "U4SuccessorTraceBinding",
    "build_u4_successor_dependency_inventory",
    "build_u4_successor_evidence",
    "build_u4_work_items",
    "load_u4_successor_profile",
    "verify_profile_commit",
    "verify_u4_successor_commit_order",
    "verify_u4_successor_dependencies",
]
