"""Append-only U5r1 grounding-completeness authority over corrected U4r1."""

from __future__ import annotations

import copy
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import field_validator, model_validator

from lab.grounding import ground_answer

from .canonical import canonical_json_bytes, sha256_bytes
from .coverage import (
    assess_pairwise_coverage,
    build_pairwise_coverage_authority,
    exact_count_gate,
    expectation_from_authority,
)
from .models import ArtifactRef, AuthorityModel, ExecutionMode, OutcomeKind
from .oracle import _name_query, _parse_prompt
from .source_snapshot import (
    NamedArtifactRef,
    SourceSnapshotManifest,
    canonical_document_bytes,
    load_source_snapshot,
)
from .store import LocalAuthorityStore, atomic_write
from .u3_successor import SuccessorCandidateLedger
from .u4_successor import (
    U4SuccessorProfile,
    build_u4_work_items,
)
from .u5_evidence import (
    U5CoverageAssessmentEntry,
    U5CoverageAssessmentSet,
    U5MutationReport,
    U5OutcomeContract,
)
from .verify_u3_successor import restore_portable_bundle as restore_u3_bundle
from .verify_u3_successor import verify_u3_successor_evidence_root
from .verify_u4_successor import restore_portable_bundle as restore_u4_bundle
from .verify_u4_successor import verify_u4_successor_evidence_root

TASK_ID = "lift.pairwise2_118house"
PROFILE_PATH = "lab/qualification/specs/phase1_pairwise2_u5r1_profile_rev2.json"
SUCCESSOR_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u5r1_draft.json"
SUCCESSOR_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip"
U4_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u4r1_draft.json"
U4_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u4r1_draft.zip"

U4_EVIDENCE_COMMIT_SHA = "268bb2b9599ff1f61d62bfa280193e927aa6e42c"
U4_ROOT_SHA256 = "82973fa07fc11faaedf429393f391d856cf16b6a9ac13ea24425e6ecaa8ca1b6"
U4_BUNDLE_SHA256 = "09bfca221540f3e6ffb47f48876496e16476ae799aa575de830d517de3d8c92e"
U4_MANIFEST_SHA256 = "9fa7748add57b0a1cf8587acd189fd664fd7ca63eeff953155a55e67d8d4d79c"
U5_BLOCKERS = (
    "external_adapter_lineage_completeness_unverified",
    "independent_reviewer_approvals_missing",
)

U5_SUCCESSOR_DEPENDENCY_PATHS = tuple(
    sorted(
        (
            "lab/graders.py",
            "lab/grounding.py",
            "lab/harness.py",
            "lab/experiments/sft_corpus.py",
            "lab/qualification/admission.py",
            "lab/qualification/build_u5_successor.py",
            "lab/qualification/canonical.py",
            "lab/qualification/coverage.py",
            "lab/qualification/models.py",
            "lab/qualification/oracle.py",
            "lab/qualification/source_snapshot.py",
            "lab/qualification/store.py",
            "lab/qualification/u3_successor.py",
            "lab/qualification/u4_evidence.py",
            "lab/qualification/u4_successor.py",
            "lab/qualification/u5_evidence.py",
            "lab/qualification/u5_successor.py",
            "lab/qualification/verify_u3_successor.py",
            "lab/qualification/verify_u4.py",
            "lab/qualification/verify_u4_successor.py",
            "lab/qualification/verify_u5_successor.py",
            "lab/solvers.py",
            "tests/test_lab/test_qualification_u5_successor.py",
            "tests/test_lab/test_qualification_u5_evidence.py",
            "tests/test_lab/test_qualification_grounding.py",
            "tests/test_lab/test_sft_exporter.py",
        )
    )
)


class U5SuccessorError(ValueError):
    pass


def _commit_sha(value: str, label: str) -> str:
    if len(value) != 40 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase Git object SHA")
    return value


def _sha256(value: str, label: str) -> str:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


class U5SuccessorProfile(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u5-successor-profile/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    implementation_commit_sha: str
    u4_evidence_commit_sha: Literal[U4_EVIDENCE_COMMIT_SHA]
    u4_root_path: Literal["lab/qualification/registry/phase1_pairwise2_u4r1_draft.json"]
    u4_bundle_path: Literal["lab/qualification/portable/phase1_pairwise2_u4r1_draft.zip"]
    u4_root_sha256: Literal[U4_ROOT_SHA256]
    u4_bundle_sha256: Literal[U4_BUNDLE_SHA256]
    u4_manifest_sha256: Literal[U4_MANIFEST_SHA256]
    selected_answerable_population: Literal[30]
    heldout_answerable_population: Literal[23]
    ambiguity_refusal_population: Literal[7]
    retained_blockers: tuple[str, ...]
    execution_mode: Literal["qualification_only"]
    analysis_only: Literal[True]
    claim_eligible: Literal[False]

    @field_validator("implementation_commit_sha", "u4_evidence_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit_sha(value, "U5 successor commit identity")

    @field_validator("u4_root_sha256", "u4_bundle_sha256", "u4_manifest_sha256")
    @classmethod
    def _digests(cls, value: str):
        return _sha256(value, "U5 successor predecessor identity")

    @model_validator(mode="after")
    def _scope(self):
        if self.retained_blockers != U5_BLOCKERS:
            raise ValueError("U5 successor blockers differ from the exact inherited scope")
        return self


class U5SuccessorDependencyInventory(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u5-successor-dependencies/v1"]
    implementation_commit_sha: str
    files: tuple[NamedArtifactRef, ...]

    @field_validator("implementation_commit_sha")
    @classmethod
    def _implementation(cls, value: str):
        return _commit_sha(value, "implementation_commit_sha")

    @model_validator(mode="after")
    def _exact(self):
        if tuple(item.name for item in self.files) != U5_SUCCESSOR_DEPENDENCY_PATHS:
            raise ValueError("U5 successor dependency paths are partial or substituted")
        return self


class U5SuccessorCoverageBinding(AuthorityModel):
    candidate_id: str
    cohort: Literal["selected_answerable", "heldout_answerable"]
    prompt_sha256: str
    u4_trace: ArtifactRef
    certificate: ArtifactRef
    expected_records: ArtifactRef

    @field_validator("candidate_id", "prompt_sha256")
    @classmethod
    def _hashes(cls, value: str):
        return _sha256(value, "coverage binding identity")


class U5SuccessorNotApplicableBinding(AuthorityModel):
    candidate_id: str
    cohort: Literal["selected_ambiguity"]
    prompt_sha256: str
    u4_trace: ArtifactRef
    disposition: Literal["not_applicable"] = "not_applicable"
    reason: Literal["grounding_coverage_not_applicable_to_refusal"] = (
        "grounding_coverage_not_applicable_to_refusal"
    )
    expected_outcome: Literal["refused"] = "refused"
    expected_refusal_reason: Literal["person_ambiguous"] = "person_ambiguous"

    @field_validator("candidate_id", "prompt_sha256")
    @classmethod
    def _hashes(cls, value: str):
        return _sha256(value, "not-applicable binding identity")


class U5SuccessorNotApplicableSet(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u5-successor-not-applicable/v1"]
    items: tuple[U5SuccessorNotApplicableBinding, ...]

    @model_validator(mode="after")
    def _population(self):
        ids = tuple(item.candidate_id for item in self.items)
        if len(ids) != 7 or ids != tuple(sorted(set(ids))):
            raise ValueError("U5 successor requires exactly seven typed ambiguity exclusions")
        return self


class U5SuccessorEvidenceManifest(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u5-successor-evidence/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    profile_commit_sha: str
    implementation_commit_sha: str
    profile: ArtifactRef
    dependency_inventory: ArtifactRef
    u4_evidence_commit_sha: Literal[U4_EVIDENCE_COMMIT_SHA]
    u4_root_sha256: Literal[U4_ROOT_SHA256]
    u4_bundle_sha256: Literal[U4_BUNDLE_SHA256]
    u4_manifest_sha256: Literal[U4_MANIFEST_SHA256]
    u4_root: ArtifactRef
    u4_bundle: ArtifactRef
    answerable_coverage_population: Literal[53]
    ambiguity_refusal_population: Literal[7]
    coverage_bindings: tuple[U5SuccessorCoverageBinding, ...]
    not_applicable: ArtifactRef
    assessments: ArtifactRef
    mutation_report: ArtifactRef
    outcome_contract: ArtifactRef
    blockers: tuple[str, ...]
    qualification_state: Literal["draft"]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("profile_commit_sha", "implementation_commit_sha", "u4_evidence_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit_sha(value, "manifest commit identity")

    @model_validator(mode="after")
    def _scope(self):
        ids = tuple(item.candidate_id for item in self.coverage_bindings)
        counts = {
            cohort: sum(item.cohort == cohort for item in self.coverage_bindings)
            for cohort in ("selected_answerable", "heldout_answerable")
        }
        if ids != tuple(sorted(set(ids))) or counts != {
            "selected_answerable": 30,
            "heldout_answerable": 23,
        }:
            raise ValueError("U5 successor coverage population is partial or substituted")
        if self.u4_root.sha256 != self.u4_root_sha256:
            raise ValueError("embedded U4 successor root differs from its pinned identity")
        if self.u4_bundle.sha256 != self.u4_bundle_sha256:
            raise ValueError("embedded U4 successor bundle differs from its pinned identity")
        if self.blockers != U5_BLOCKERS:
            raise ValueError("U5 successor blockers differ from U4")
        return self


class U5SuccessorEvidenceRoot(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u5-successor-root/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    evidence_manifest: ArtifactRef
    u4_root_sha256: Literal[U4_ROOT_SHA256]
    blockers: tuple[str, ...]
    qualification_state: Literal["draft"]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _scope(self):
        if self.blockers != U5_BLOCKERS:
            raise ValueError("U5 successor root blockers differ from U4")
        return self


@dataclass(frozen=True)
class BuiltU5SuccessorEvidence:
    root: U5SuccessorEvidenceRoot
    manifest: U5SuccessorEvidenceManifest
    manifest_ref: ArtifactRef
    relevant_records_checked: int


def _artifact(store: LocalAuthorityStore, value: Any) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(value))


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U5SuccessorError(f"noncanonical {model_type.__name__}")
    return model


def load_u5_successor_profile(path: Path) -> tuple[U5SuccessorProfile, bytes]:
    payload = path.read_bytes()
    profile = U5SuccessorProfile.model_validate_json(payload)
    if payload != canonical_document_bytes(profile):
        raise U5SuccessorError("U5 successor profile is not canonical")
    return profile, payload


def _git_show(repo: Path, commit: str, path: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"], cwd=repo, check=True, capture_output=True
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U5SuccessorError(f"cannot read {path} from commit {commit}") from exc


def verify_u5_successor_commit_order(
    repo: Path, predecessor_commit: str, implementation_commit: str, profile_commit: str
) -> None:
    for commit in (predecessor_commit, implementation_commit, profile_commit):
        _commit_sha(commit, "U5 successor commit")
    try:
        for older, newer in (
            (predecessor_commit, implementation_commit),
            (implementation_commit, profile_commit),
            (profile_commit, "HEAD"),
        ):
            subprocess.run(
                ["git", "merge-base", "--is-ancestor", older, newer],
                cwd=repo,
                check=True,
                capture_output=True,
            )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U5SuccessorError(
            "U5 successor commit order is not predecessor -> implementation -> profile -> evidence"
        ) from exc


def verify_profile_commit(
    repo: Path, profile_commit: str, profile_bytes: bytes, profile: U5SuccessorProfile
) -> None:
    committed = _git_show(repo, profile_commit, PROFILE_PATH)
    if committed.replace(b"\r\n", b"\n") != profile_bytes.replace(b"\r\n", b"\n"):
        raise U5SuccessorError("U5 successor profile differs from its governing commit")
    verify_u5_successor_commit_order(
        repo,
        profile.u4_evidence_commit_sha,
        profile.implementation_commit_sha,
        profile_commit,
    )


def build_u5_successor_dependency_inventory(
    repo: Path,
    store: LocalAuthorityStore,
    implementation_commit: str,
    *,
    require_current_checkout: bool = True,
) -> U5SuccessorDependencyInventory:
    files = []
    for relative in U5_SUCCESSOR_DEPENDENCY_PATHS:
        committed = _git_show(repo, implementation_commit, relative)
        if require_current_checkout:
            current = (repo / relative).read_bytes()
            if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
                raise U5SuccessorError(f"U5 successor dependency {relative} differs from commit")
        files.append(
            NamedArtifactRef(
                name=relative,
                artifact=store.put_bytes(committed, media_type="text/x-python"),
            )
        )
    return U5SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u5-successor-dependencies/v1",
        implementation_commit_sha=implementation_commit,
        files=tuple(files),
    )


def verify_u5_successor_dependencies(
    inventory: U5SuccessorDependencyInventory,
    store: LocalAuthorityStore,
    repo: Path,
    *,
    require_current_checkout: bool = True,
) -> None:
    for item in inventory.files:
        committed = _git_show(repo, inventory.implementation_commit_sha, item.name)
        adopted = store.get_bytes(item.artifact)
        if committed != adopted:
            raise U5SuccessorError(f"U5 successor dependency {item.name} is substituted")
        if require_current_checkout:
            current = (repo / item.name).read_bytes()
            if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
                raise U5SuccessorError(f"U5 successor runtime dependency {item.name} differs")


def _votes(snapshot, person_id: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted(
            (row["values"]["vote_event_id"], row["values"]["option"])
            for row in snapshot.vote_rows_for_person(person_id)
        )
    )


def _gold(records: dict[str, tuple[tuple[str, str], ...]], pair: tuple[str, str]):
    left, right = dict(records[pair[0]]), dict(records[pair[1]])
    shared = sorted(
        event
        for event in left.keys() & right.keys()
        if left[event] in {"yea", "nay"} and right[event] in {"yea", "nay"}
    )
    return {
        "agreements": sum(left[event] == right[event] for event in shared),
        "shared_events": len(shared),
    }


def _trajectory(trace: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "tool": call["tool"],
            "arguments": call["arguments"],
            "result": call["observation_raw_text"],
        }
        for call in trace["calls"]
    ]


def _mutate_payload(trajectory: list[dict], person_id: str, mutate) -> list[dict]:
    changed = copy.deepcopy(trajectory)
    step = next(
        item
        for item in changed
        if item["tool"] == "get_member_vote_positions"
        and item["arguments"]["person_id"] == person_id
    )
    payload = json.loads(step["result"])
    mutate(payload)
    step["result"] = json.dumps(payload, separators=(",", ":"))
    return changed


def _mutation_checks(params, prompt, trajectory, authority) -> None:
    person_id = params["person_a"]

    def subset(payload):
        payload["rows"].pop()
        payload["count"] -= 1

    def duplicate(payload):
        payload["rows"].append(copy.deepcopy(payload["rows"][0]))
        payload["count"] += 1

    def malformed(payload):
        payload["legend"].pop("columns")

    mutations = [
        _mutate_payload(trajectory, person_id, subset),
        _mutate_payload(trajectory, person_id, duplicate),
        _mutate_payload(trajectory, person_id, malformed),
    ]
    wrong_scope = copy.deepcopy(trajectory)
    next(item for item in wrong_scope if item["tool"] == "get_member_vote_positions")["arguments"][
        "congress"
    ] = "117"
    mutations.append(wrong_scope)
    for mutated in mutations:
        assessment, _ = assess_pairwise_coverage(
            params=params,
            prompt=prompt,
            trajectory=mutated,
            authority=authority,
            expectation=expectation_from_authority(authority),
        )
        if assessment.status.value == "complete":
            raise U5SuccessorError("required U5 successor mutation retained complete coverage")


def _load_u3_from_u4(store: LocalAuthorityStore, u4_manifest, repo: Path):
    with tempfile.TemporaryDirectory() as raw:
        directory = Path(raw)
        root_path = directory / "u3-root.json"
        bundle_path = directory / "u3-bundle.zip"
        atomic_write(root_path, store.get_bytes(u4_manifest.u3_root))
        atomic_write(bundle_path, store.get_bytes(u4_manifest.u3_bundle))
        u3_store = LocalAuthorityStore(directory / "u3-store")
        restore_u3_bundle(bundle_path, u3_store)
        _, u3_manifest, selected = verify_u3_successor_evidence_root(root_path, u3_store, repo=repo)
        source_manifest = _load_model(u3_store, u3_manifest.source_manifest, SourceSnapshotManifest)
        snapshot = load_source_snapshot(
            source_manifest, u3_store.get_bytes(u3_manifest.source_snapshot)
        )
        ledger = _load_model(u3_store, u3_manifest.candidate_ledger, SuccessorCandidateLedger)
        return snapshot, ledger, selected, u3_manifest


def build_u5_successor_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    profile_path: Path,
    profile_commit_sha: str,
    u4_root_path: Path,
    u4_bundle_path: Path,
    require_current_checkout: bool = True,
) -> BuiltU5SuccessorEvidence:
    repo = repo.resolve()
    profile, profile_bytes = load_u5_successor_profile(profile_path)
    verify_profile_commit(repo, profile_commit_sha, profile_bytes, profile)
    inventory = build_u5_successor_dependency_inventory(
        repo,
        store,
        profile.implementation_commit_sha,
        require_current_checkout=require_current_checkout,
    )
    inventory_ref = _artifact(store, inventory)

    root_bytes, bundle_bytes = u4_root_path.read_bytes(), u4_bundle_path.read_bytes()
    if sha256_bytes(root_bytes) != U4_ROOT_SHA256 or sha256_bytes(bundle_bytes) != U4_BUNDLE_SHA256:
        raise U5SuccessorError("local U4 successor evidence differs from the adopted profile")
    if _git_show(repo, U4_EVIDENCE_COMMIT_SHA, U4_ROOT_PATH) != root_bytes:
        raise U5SuccessorError("U4 successor root differs from its adopted evidence commit")
    if _git_show(repo, U4_EVIDENCE_COMMIT_SHA, U4_BUNDLE_PATH) != bundle_bytes:
        raise U5SuccessorError("U4 successor bundle differs from its adopted evidence commit")
    u4_root_ref = store.put_bytes(root_bytes)
    u4_bundle_ref = store.put_bytes(bundle_bytes, media_type="application/zip")
    restore_u4_bundle(u4_bundle_path, store, u4_root_path)
    u4_root, u4_manifest, counts = verify_u4_successor_evidence_root(u4_root_path, store, repo=repo)
    if u4_root.evidence_manifest.sha256 != U4_MANIFEST_SHA256 or counts != {
        "selected_answerable": 30,
        "heldout_answerable": 23,
        "selected_ambiguity": 7,
    }:
        raise U5SuccessorError("verified U4 successor population or manifest differs")
    u4_profile = _load_model(store, u4_manifest.profile, U4SuccessorProfile)
    snapshot, ledger, selected_items, u3_manifest = _load_u3_from_u4(store, u4_manifest, repo)
    work = build_u4_work_items(snapshot, ledger, selected_items, u4_profile)
    u4_bindings = {binding.candidate_id: binding for binding in u4_manifest.trace_bindings}

    coverage_bindings = []
    exclusions = []
    assessments = []
    relevant_records_checked = 0
    for item in work:
        binding = u4_bindings[item.candidate_id]
        if binding.cohort != item.cohort or binding.prompt_sha256 != sha256_bytes(
            item.prompt.encode("utf-8")
        ):
            raise U5SuccessorError("U4 trace identity differs from regenerated population")
        if item.cohort == "selected_ambiguity":
            trace = json.loads(store.get_bytes(binding.trace))
            if trace.get("outcome") != {
                "failure_code": None,
                "failure_detail": None,
                "kind": "refused",
                "refusal_reason": "person_ambiguous",
            }:
                raise U5SuccessorError("U4 ambiguity trace is not the typed refusal authority")
            exclusions.append(
                U5SuccessorNotApplicableBinding(
                    candidate_id=item.candidate_id,
                    cohort="selected_ambiguity",
                    prompt_sha256=binding.prompt_sha256,
                    u4_trace=binding.trace,
                )
            )
            continue
        if item.pair is None or item.expected_answer is None:
            raise U5SuccessorError("answerable U4 item lacks a frozen pair or answer")
        pair = item.pair
        trace = json.loads(store.get_bytes(binding.trace))
        expected_records = {person_id: _votes(snapshot, person_id) for person_id in pair}
        params = {"person_a": pair[0], "person_b": pair[1], "congress": "118", "chamber": "house"}
        display_a, display_b, congress, chamber = _parse_prompt(item.prompt)
        if (congress, chamber) != ("118", "house"):
            raise U5SuccessorError("prompt-derived coverage scope differs from U3")
        authority = build_pairwise_coverage_authority(
            candidate_id=item.candidate_id,
            prompt=item.prompt,
            params=params,
            expected_records=expected_records,
            resolution_names=(_name_query(display_a), _name_query(display_b)),
            source_snapshot_sha256=u3_manifest.source_snapshot.sha256,
            u3_root_sha256=u4_manifest.u3_root_sha256,
            u4_root_sha256=U4_ROOT_SHA256,
            u4_manifest_sha256=U4_MANIFEST_SHA256,
        )
        trajectory = _trajectory(trace)
        assessment, records = assess_pairwise_coverage(
            params=params,
            prompt=item.prompt,
            trajectory=trajectory,
            authority=authority,
            expectation=expectation_from_authority(authority),
        )
        grounded = ground_answer(
            TASK_ID, params, item.expected_answer, records, coverage=assessment
        )
        if assessment.status.value != "complete" or grounded != 1.0:
            raise U5SuccessorError("complete U4 trace failed U5 successor grounding")
        _mutation_checks(params, item.prompt, trajectory, authority)
        identities = set(authority.expected_records)
        if len(identities) != len(authority.expected_records):
            raise U5SuccessorError("expected tagged record universe is not unique")
        for record in authority.expected_records:
            remaining = len(authority.expected_records) - int(record in identities)
            if exact_count_gate(
                observed_count=remaining,
                expected_count=authority.certificate.expected_tagged_union_count,
            ):
                raise U5SuccessorError("relevant-record removal retained expected cardinality")
            relevant_records_checked += 1
        certificate_ref = _artifact(store, authority.certificate)
        records_ref = store.put_bytes(canonical_json_bytes(authority.expected_records))
        coverage_bindings.append(
            U5SuccessorCoverageBinding(
                candidate_id=item.candidate_id,
                cohort=item.cohort,
                prompt_sha256=binding.prompt_sha256,
                u4_trace=binding.trace,
                certificate=certificate_ref,
                expected_records=records_ref,
            )
        )
        recomputed = _gold(
            {
                person_id: tuple(
                    (row["vote_event_id"], row["option"])
                    for row in records
                    if row["person_id"] == person_id
                )
                for person_id in pair
            },
            pair,
        )
        assessments.append(
            U5CoverageAssessmentEntry(
                candidate_id=item.candidate_id,
                certificate_sha256=certificate_ref.sha256,
                expected_answer=item.expected_answer,
                recomputed_answer=recomputed,
            )
        )

    coverage_bindings.sort(key=lambda item: item.candidate_id)
    exclusions.sort(key=lambda item: item.candidate_id)
    assessments.sort(key=lambda item: item.candidate_id)
    assessment_ref = _artifact(store, U5CoverageAssessmentSet(items=tuple(assessments)))
    exclusion_ref = _artifact(
        store,
        U5SuccessorNotApplicableSet(
            schema_version="phase1-pairwise2-u5-successor-not-applicable/v1",
            items=tuple(exclusions),
        ),
    )
    mutation_ref = _artifact(
        store,
        U5MutationReport(
            record_deletion_implications_checked=relevant_records_checked,
            record_deletion_implications_rejected=relevant_records_checked,
            full_assessor_candidate_deletions_checked=53,
            full_assessor_candidate_deletions_rejected=53,
        ),
    )
    outcome_ref = _artifact(
        store, U5OutcomeContract(kinds=tuple(sorted(item.value for item in OutcomeKind)))
    )
    profile_ref = store.put_bytes(profile_bytes)
    manifest = U5SuccessorEvidenceManifest(
        schema_version="phase1-pairwise2-u5-successor-evidence/v1",
        task_id=TASK_ID,
        profile_commit_sha=profile_commit_sha,
        implementation_commit_sha=profile.implementation_commit_sha,
        profile=profile_ref,
        dependency_inventory=inventory_ref,
        u4_evidence_commit_sha=U4_EVIDENCE_COMMIT_SHA,
        u4_root_sha256=U4_ROOT_SHA256,
        u4_bundle_sha256=U4_BUNDLE_SHA256,
        u4_manifest_sha256=U4_MANIFEST_SHA256,
        u4_root=u4_root_ref,
        u4_bundle=u4_bundle_ref,
        answerable_coverage_population=53,
        ambiguity_refusal_population=7,
        coverage_bindings=tuple(coverage_bindings),
        not_applicable=exclusion_ref,
        assessments=assessment_ref,
        mutation_report=mutation_ref,
        outcome_contract=outcome_ref,
        blockers=U5_BLOCKERS,
        qualification_state="draft",
    )
    manifest_ref = _artifact(store, manifest)
    root = U5SuccessorEvidenceRoot(
        schema_version="phase1-pairwise2-u5-successor-root/v1",
        task_id=TASK_ID,
        evidence_manifest=manifest_ref,
        u4_root_sha256=U4_ROOT_SHA256,
        blockers=U5_BLOCKERS,
        qualification_state="draft",
    )
    return BuiltU5SuccessorEvidence(root, manifest, manifest_ref, relevant_records_checked)


__all__ = [
    "PROFILE_PATH",
    "SUCCESSOR_BUNDLE_PATH",
    "SUCCESSOR_ROOT_PATH",
    "U4_BUNDLE_PATH",
    "U4_ROOT_PATH",
    "U5_SUCCESSOR_DEPENDENCY_PATHS",
    "BuiltU5SuccessorEvidence",
    "U5SuccessorCoverageBinding",
    "U5SuccessorDependencyInventory",
    "U5SuccessorError",
    "U5SuccessorEvidenceManifest",
    "U5SuccessorEvidenceRoot",
    "U5SuccessorNotApplicableBinding",
    "U5SuccessorNotApplicableSet",
    "U5SuccessorProfile",
    "build_u5_successor_dependency_inventory",
    "build_u5_successor_evidence",
    "load_u5_successor_profile",
    "verify_profile_commit",
    "verify_u5_successor_commit_order",
    "verify_u5_successor_dependencies",
]
