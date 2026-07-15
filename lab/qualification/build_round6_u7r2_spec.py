"""Deterministic, Git-authenticated builder for the Round-6 U7r2 freeze inputs.

This module deliberately does not execute a model or authorize provider traffic.  It
recovers the adopted U3/U5/U6 lineage from committed portable evidence, derives the
single zero-weight apparatus-smoke item from the authenticated holdout and source
snapshot, and emits the draft experiment predicate documents interpreted by the exact
implementation commit supplied by the caller.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .experiment_spec import (
    BASE_MODEL_ID,
    ROUND6_PAIRWISE_RETRY_HASH,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
    AuthenticatedSpecAuthority,
    CellCoefficient,
    ClaimLicense,
    ContrastContract,
    CounterbalancedScheduleProtocol,
    DecodingContract,
    EndpointContract,
    ExposureAxisPolicy,
    ExposureContract,
    FactorialCell,
    HistoricalEvidencePolicy,
    IdentityPin,
    IncidentContract,
    InterleavingCacheContract,
    MultiplicityContract,
    PopulationContract,
    RandomizationContract,
    RetryStoppingContract,
    Round6ExperimentSpec,
    RuntimeDependencyContract,
    SpendContract,
    StageContract,
    ToolSurfaceContract,
    build_runtime_dependency_contract,
    compile_counterbalanced_schedule,
    compile_round6_plan,
    load_counterbalanced_schedule_protocol,
    load_frozen_confirmatory_instances,
)
from .models import ArtifactRef, AuthorityModel
from .semantic_canary import (
    SEMANTIC_CANARY_ARTIFACT_PATH,
    SEMANTIC_CANARY_ARTIFACT_SHA256,
    SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    canonical_semantic_canary_bytes,
)
from .store import atomic_write
from .u7_experiment_contract import (
    U6_BUNDLE_SHA256,
    U6_EVIDENCE_COMMIT_SHA,
    U6_MANIFEST_SHA256,
    U6_ROOT_SHA256,
    U7_BLOCKERS,
    U7_SUCCESSOR_SEQUENCE,
    U3PopulationAuthority,
    U6PredecessorDescriptor,
    canonical_document_bytes,
    git_show,
    verify_historical_u6_lineage,
)

TASK_ID = "lift.pairwise2_118house"
SCHEMA_VERSION = "round6-u7r2-freeze-profile-inputs/v1"
GENERATOR_PATH = "lab/qualification/build_round6_u7r2_spec.py"
EXPERIMENT_SPEC_PATH = "lab/qualification/specs/round6_pairwise2_u7r2_experiment.json"
SCHEDULE_PATH = "lab/qualification/specs/round6_pairwise2_u7r2_schedule.json"
SMOKE_PROMPT_PATH = "lab/qualification/specs/round6_pairwise2_u7r2_smoke_prompt.txt"
SMOKE_GOLD_PATH = "lab/qualification/specs/round6_pairwise2_u7r2_smoke_gold.json"
PROFILE_INPUTS_PATH = "lab/qualification/specs/round6_pairwise2_u7r2_profile_inputs.json"
_CANONICAL_OUTPUT_PATHS = (
    EXPERIMENT_SPEC_PATH,
    SCHEDULE_PATH,
    SMOKE_PROMPT_PATH,
    SMOKE_GOLD_PATH,
    PROFILE_INPUTS_PATH,
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_TOOL_PIN_PATHS = {
    "tool_schema_sha256": "lab/harness.py",
    "tool_implementation_sha256": "lab/harness_mechanisms.py",
    "tool_executor_sha256": "lab/harness_frame.py",
    "observation_encoding_sha256": "lab/trace.py",
}


class Round6FreezeError(ValueError):
    """The requested freeze cannot be derived from exact committed authority."""


class SmokeSourceAuthority(AuthorityModel):
    """Recomputation closure for the generated (not historical) smoke item."""

    schema_version: Literal["round6-smoke-source-authority/u7r2"] = (
        "round6-smoke-source-authority/u7r2"
    )
    candidate_id: str
    candidate_row_sha256: str
    entity_tuple: tuple[str, str]
    candidate_ledger: IdentityPin
    source_snapshot: IdentityPin
    renderer: Literal["u4-successor-heldout-prompt/v1"] = "u4-successor-heldout-prompt/v1"
    gold_recomputer: Literal["mutual-yea-nay-intersection/v1"] = (
        "mutual-yea-nay-intersection/v1"
    )
    u5_prompt_sha256: str
    u5_certificate: ArtifactRef
    u5_expected_records: ArtifactRef

    @field_validator("candidate_id", "candidate_row_sha256", "u5_prompt_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("smoke-source identities must be full lowercase SHA-256")
        return value


class Round6U7r2ProfileInputs(AuthorityModel):
    """Deterministic inputs used after the spec/prereg commits to mint the U7 profile."""

    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    task_id: Literal[TASK_ID] = TASK_ID
    implementation_commit_sha: str
    experiment_spec: IdentityPin
    experiment_spec_semantic_sha256: str
    schedule: IdentityPin
    apparatus_smoke_prompt: IdentityPin
    apparatus_smoke_gold: IdentityPin
    semantic_canary: IdentityPin
    provider_package_pins: tuple[
        Literal["tinker==0.22.7"], Literal["tinker-cookbook==0.4.3"]
    ] = ("tinker==0.22.7", "tinker-cookbook==0.4.3")
    smoke_source: SmokeSourceAuthority
    u3_evidence_commit_sha: str
    u3_root_sha256: str
    u3_manifest_sha256: str
    u3_bundle_sha256: str
    u5_evidence_commit_sha: str
    u5_root_sha256: str
    u5_manifest_sha256: str
    u5_bundle_sha256: str
    u6_evidence_commit_sha: Literal[U6_EVIDENCE_COMMIT_SHA] = U6_EVIDENCE_COMMIT_SHA
    u6_root_sha256: Literal[U6_ROOT_SHA256] = U6_ROOT_SHA256
    u6_manifest_sha256: Literal[U6_MANIFEST_SHA256] = U6_MANIFEST_SHA256
    u6_bundle_sha256: Literal[U6_BUNDLE_SHA256] = U6_BUNDLE_SHA256
    blockers: tuple[str, ...] = U7_BLOCKERS
    successor_sequence: tuple[str, ...] = U7_SUCCESSOR_SEQUENCE
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    round6_execution_authorized: Literal[False] = False
    claim_eligible: Literal[False] = False

    @field_validator(
        "implementation_commit_sha", "u3_evidence_commit_sha", "u5_evidence_commit_sha"
    )
    @classmethod
    def _commits(cls, value: str) -> str:
        if not _COMMIT.fullmatch(value):
            raise ValueError("profile-input commit identities must be exact Git commits")
        return value

    @field_validator(
        "experiment_spec_semantic_sha256",
        "u3_root_sha256",
        "u3_manifest_sha256",
        "u3_bundle_sha256",
        "u5_root_sha256",
        "u5_manifest_sha256",
        "u5_bundle_sha256",
    )
    @classmethod
    def _digests(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("profile-input artifact identities must be SHA-256")
        return value

    @model_validator(mode="after")
    def _closed(self):
        if self.blockers != U7_BLOCKERS or self.successor_sequence != U7_SUCCESSOR_SEQUENCE:
            raise ValueError("freeze inputs lost the exact U8/U9 blocker sequence")
        return self


@dataclass(frozen=True)
class AuthenticatedFreezeLineage:
    predecessor: U6PredecessorDescriptor
    population: U3PopulationAuthority
    prompt_inventory_payload: bytes
    smoke_prompt: str
    smoke_gold: dict[str, int]
    smoke_source: SmokeSourceAuthority
    u5_evidence_commit_sha: str
    u5_root: IdentityPin
    u5_root_sha256: str
    u5_manifest_sha256: str
    u5_bundle: IdentityPin
    u5_bundle_sha256: str


@dataclass(frozen=True)
class BuiltRound6U7r2Freeze:
    spec: Round6ExperimentSpec
    protocol: CounterbalancedScheduleProtocol
    profile_inputs: Round6U7r2ProfileInputs
    spec_bytes: bytes
    schedule_bytes: bytes
    smoke_prompt_bytes: bytes
    smoke_gold_bytes: bytes
    profile_inputs_bytes: bytes


def _pin(path: str, payload: bytes) -> IdentityPin:
    return IdentityPin(path=path, sha256=sha256_bytes(payload), size_bytes=len(payload))


def _artifact_pin(ref: ArtifactRef) -> IdentityPin:
    if ref.size_bytes is None or ref.size_bytes <= 0:
        raise Round6FreezeError("historical artifact lacks a positive byte size")
    return IdentityPin(path=ref.uri, sha256=ref.sha256, size_bytes=ref.size_bytes)


def _zip_objects(payload: bytes, *, label: str) -> dict[str, bytes]:
    objects: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            names = tuple(info.filename for info in infos)
            if not names or names != tuple(sorted(set(names))):
                raise Round6FreezeError(
                    f"{label} bundle members are empty, duplicated, or unordered"
                )
            for info in infos:
                match = re.fullmatch(r"sha256/([0-9a-f]{2})/([0-9a-f]{64})", info.filename)
                if match is None or match.group(1) != match.group(2)[:2]:
                    raise Round6FreezeError(f"{label} bundle contains a malformed member")
                item = archive.read(info)
                if sha256_bytes(item) != match.group(2):
                    raise Round6FreezeError(f"{label} bundle member failed its digest")
                objects[match.group(2)] = item
    except zipfile.BadZipFile as exc:
        raise Round6FreezeError(f"{label} bundle is not a ZIP archive") from exc
    return objects


def _json_document(payload: bytes, *, label: str) -> Any:
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Round6FreezeError(f"{label} is malformed JSON") from exc
    if canonical_document_bytes(value) != payload:
        raise Round6FreezeError(f"{label} is not canonical pretty JSON")
    return value


def _artifact_payload(
    objects: dict[str, bytes], raw: Any, *, label: str
) -> tuple[ArtifactRef, bytes]:
    try:
        ref = ArtifactRef.model_validate(raw)
        payload = objects[ref.sha256]
    except (KeyError, ValueError) as exc:
        raise Round6FreezeError(f"{label} artifact is missing") from exc
    if ref.size_bytes != len(payload) or sha256_bytes(payload) != ref.sha256:
        raise Round6FreezeError(f"{label} artifact differs from its historical reference")
    return ref, payload


def _git_authority_bundle(
    repo: Path,
    *,
    commit: str,
    root_path: str,
    root_sha256: str,
    bundle_path: str,
    bundle_sha256: str,
    label: str,
) -> tuple[dict[str, Any], dict[str, bytes], str, IdentityPin, IdentityPin]:
    root_payload = git_show(repo, commit, root_path)
    bundle_payload = git_show(repo, commit, bundle_path)
    if sha256_bytes(root_payload) != root_sha256 or sha256_bytes(bundle_payload) != bundle_sha256:
        raise Round6FreezeError(f"{label} Git evidence differs from its adopted identity")
    root = _json_document(root_payload, label=f"{label} root")
    if not isinstance(root, dict):
        raise Round6FreezeError(f"{label} root is not an object")
    objects = _zip_objects(bundle_payload, label=label)
    manifest_ref, manifest_payload = _artifact_payload(
        objects, root.get("evidence_manifest"), label=f"{label} manifest"
    )
    manifest = _json_document(manifest_payload, label=f"{label} manifest")
    if not isinstance(manifest, dict):
        raise Round6FreezeError(f"{label} manifest is not an object")
    return (
        manifest,
        objects,
        manifest_ref.sha256,
        IdentityPin(path=root_path, sha256=root_sha256, size_bytes=len(root_payload)),
        IdentityPin(path=bundle_path, sha256=bundle_sha256, size_bytes=len(bundle_payload)),
    )


def _source_rows(payload: bytes) -> tuple[dict[str, Any], ...]:
    rows: list[dict[str, Any]] = []
    for position, line in enumerate(payload.splitlines(), start=1):
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Round6FreezeError(f"source snapshot row {position} is malformed") from exc
        if not isinstance(row, dict) or canonical_json_bytes(row) != line:
            raise Round6FreezeError(f"source snapshot row {position} is noncanonical")
        rows.append(row)
    if not rows or payload != b"\n".join(canonical_json_bytes(row) for row in rows) + b"\n":
        raise Round6FreezeError("source snapshot byte stream is noncanonical")
    return tuple(rows)


def _derive_smoke(
    *,
    population: U3PopulationAuthority,
    candidate_ledger_payload: bytes,
    source_snapshot_payload: bytes,
    u5_manifest: dict[str, Any],
    u5_objects: dict[str, bytes],
) -> tuple[str, dict[str, int], SmokeSourceAuthority]:
    ledger = _json_document(candidate_ledger_payload, label="U3 candidate ledger")
    candidates = ledger.get("candidates") if isinstance(ledger, dict) else None
    if not isinstance(candidates, list):
        raise Round6FreezeError("U3 candidate ledger has no candidate population")
    smoke_id = population.answerable_holdout_instance_ids[0]
    matches = [
        item
        for item in candidates
        if isinstance(item, dict) and item.get("candidate_id") == smoke_id
    ]
    if len(matches) != 1:
        raise Round6FreezeError("selected smoke holdout is missing or duplicated")
    candidate = matches[0]
    pair = candidate.get("entity_tuple")
    if (
        candidate.get("construction_class") != "answerable_pair"
        or candidate.get("disposition") != "not_selected"
        or candidate.get("selected") is not False
        or candidate.get("valid") is not True
        or not isinstance(pair, list)
        or len(pair) != 2
        or any(not isinstance(value, str) or not value for value in pair)
    ):
        raise Round6FreezeError("smoke candidate is not an exact valid answerable holdout")
    rows = _source_rows(source_snapshot_payload)
    people = {
        row["identity"]: row["values"]
        for row in rows
        if row.get("table") == "people" and isinstance(row.get("values"), dict)
    }
    votes: dict[str, dict[str, str]] = {pair[0]: {}, pair[1]: {}}
    for row in rows:
        if row.get("table") != "vote_records" or not isinstance(row.get("values"), dict):
            continue
        values = row["values"]
        person_id = values.get("person_id")
        if person_id in votes:
            event_id, option = values.get("vote_event_id"), values.get("option")
            if (
                not isinstance(event_id, str)
                or not isinstance(option, str)
                or event_id in votes[person_id]
            ):
                raise Round6FreezeError("source snapshot has a malformed or duplicate vote record")
            votes[person_id][event_id] = option
    try:
        left_name, right_name = people[pair[0]]["name"], people[pair[1]]["name"]
    except KeyError as exc:
        raise Round6FreezeError("smoke pair is absent from the source people table") from exc
    prompt = (
        "Across the roll-call votes on bills and resolutions in the 118th House of "
        f"Representatives (any question type), on how many did both {left_name} and {right_name} "
        "vote yea or nay (shared_events), and on how many of those did they vote the "
        "same way (agreements)?"
    )
    shared = sorted(
        event_id
        for event_id in votes[pair[0]].keys() & votes[pair[1]].keys()
        if votes[pair[0]][event_id] in {"yea", "nay"}
        and votes[pair[1]][event_id] in {"yea", "nay"}
    )
    gold = {
        "agreements": sum(votes[pair[0]][event] == votes[pair[1]][event] for event in shared),
        "shared_events": len(shared),
    }
    bindings = u5_manifest.get("coverage_bindings")
    if not isinstance(bindings, list):
        raise Round6FreezeError("U5 successor has no coverage bindings")
    matched = [
        item
        for item in bindings
        if isinstance(item, dict) and item.get("candidate_id") == smoke_id
    ]
    if len(matched) != 1 or matched[0].get("cohort") != "heldout_answerable":
        raise Round6FreezeError("U5 does not bind the selected smoke holdout")
    binding = matched[0]
    if binding.get("prompt_sha256") != sha256_bytes(prompt.encode("utf-8")):
        raise Round6FreezeError("derived smoke prompt differs from U5 authority")
    assessments_ref, assessments_payload = _artifact_payload(
        u5_objects, u5_manifest.get("assessments"), label="U5 assessments"
    )
    del assessments_ref
    assessments = _json_document(assessments_payload, label="U5 assessments")
    items = assessments.get("items") if isinstance(assessments, dict) else None
    assessed = [
        item
        for item in items or []
        if isinstance(item, dict) and item.get("candidate_id") == smoke_id
    ]
    if (
        len(assessed) != 1
        or assessed[0].get("expected_answer") != gold
        or assessed[0].get("recomputed_answer") != gold
    ):
        raise Round6FreezeError("derived smoke gold differs from U5 recomputation")
    certificate = ArtifactRef.model_validate(binding.get("certificate"))
    expected_records = ArtifactRef.model_validate(binding.get("expected_records"))
    _artifact_payload(u5_objects, binding.get("certificate"), label="U5 smoke certificate")
    _artifact_payload(u5_objects, binding.get("expected_records"), label="U5 smoke records")
    return prompt, gold, SmokeSourceAuthority(
        candidate_id=smoke_id,
        candidate_row_sha256=sha256_digest(candidate),
        entity_tuple=(pair[0], pair[1]),
        candidate_ledger=_artifact_pin(population.instance_inventory),
        source_snapshot=_artifact_pin(population.dataset_snapshot),
        u5_prompt_sha256=binding["prompt_sha256"],
        u5_certificate=certificate,
        u5_expected_records=expected_records,
    )


def authenticate_freeze_lineage(repo: Path) -> AuthenticatedFreezeLineage:
    """Authenticate U6→U5→U4→U3 and recover the exact bytes needed for the freeze."""

    from .u4_successor import U3_BUNDLE_PATH, U3_ROOT_PATH
    from .u6_successor import (
        U5_BUNDLE_PATH,
        U5_BUNDLE_SHA256,
        U5_EVIDENCE_COMMIT_SHA,
        U5_MANIFEST_SHA256,
        U5_ROOT_PATH,
        U5_ROOT_SHA256,
    )
    from .verify_u3_successor_runtime import (
        U3_BUNDLE_SHA256,
        U3_EVIDENCE_COMMIT_SHA,
        U3_ROOT_SHA256,
    )

    repo = repo.resolve()
    predecessor, population = verify_historical_u6_lineage(repo)
    u3_manifest, u3_objects, u3_manifest_sha256, _, _ = _git_authority_bundle(
        repo,
        commit=U3_EVIDENCE_COMMIT_SHA,
        root_path=U3_ROOT_PATH,
        root_sha256=U3_ROOT_SHA256,
        bundle_path=U3_BUNDLE_PATH,
        bundle_sha256=U3_BUNDLE_SHA256,
        label="U3 successor",
    )
    if u3_manifest_sha256 != population.manifest_sha256:
        raise Round6FreezeError("U3 manifest differs from the authenticated U6 lineage")
    ledger_ref, ledger_payload = _artifact_payload(
        u3_objects, u3_manifest.get("candidate_ledger"), label="U3 candidate ledger"
    )
    prompt_ref, prompt_payload = _artifact_payload(
        u3_objects, u3_manifest.get("regenerated_items"), label="U3 prompt inventory"
    )
    snapshot_ref, snapshot_payload = _artifact_payload(
        u3_objects, u3_manifest.get("source_snapshot"), label="U3 source snapshot"
    )
    if (ledger_ref, prompt_ref, snapshot_ref) != (
        population.instance_inventory,
        population.prompt_inventory,
        population.dataset_snapshot,
    ):
        raise Round6FreezeError("U3 source artifacts differ from the recovered population")
    u5_manifest, u5_objects, u5_manifest_sha256, u5_root, u5_bundle = (
        _git_authority_bundle(
            repo,
            commit=U5_EVIDENCE_COMMIT_SHA,
            root_path=U5_ROOT_PATH,
            root_sha256=U5_ROOT_SHA256,
            bundle_path=U5_BUNDLE_PATH,
            bundle_sha256=U5_BUNDLE_SHA256,
            label="U5 successor",
        )
    )
    if u5_manifest_sha256 != U5_MANIFEST_SHA256:
        raise Round6FreezeError("U5 manifest differs from the adopted U6 lineage")
    prompt, gold, smoke_source = _derive_smoke(
        population=population,
        candidate_ledger_payload=ledger_payload,
        source_snapshot_payload=snapshot_payload,
        u5_manifest=u5_manifest,
        u5_objects=u5_objects,
    )
    return AuthenticatedFreezeLineage(
        predecessor=predecessor,
        population=population,
        prompt_inventory_payload=prompt_payload,
        smoke_prompt=prompt,
        smoke_gold=gold,
        smoke_source=smoke_source,
        u5_evidence_commit_sha=U5_EVIDENCE_COMMIT_SHA,
        u5_root=u5_root,
        u5_root_sha256=U5_ROOT_SHA256,
        u5_manifest_sha256=U5_MANIFEST_SHA256,
        u5_bundle=u5_bundle,
        u5_bundle_sha256=U5_BUNDLE_SHA256,
    )


def _literal_assignment(source: bytes, name: str) -> Any:
    try:
        tree = ast.parse(source.decode("utf-8"))
    except (UnicodeDecodeError, SyntaxError) as exc:
        raise Round6FreezeError("committed semantic-canary source is malformed") from exc
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            try:
                return ast.literal_eval(node.value)
            except (ValueError, TypeError) as exc:
                raise Round6FreezeError(f"semantic-canary {name} is not a literal") from exc
    raise Round6FreezeError(f"semantic-canary {name} is absent from implementation commit")


def semantic_canary_pin_at_commit(repo: Path, implementation_commit_sha: str) -> IdentityPin:
    source = git_show(
        repo, implementation_commit_sha, "lab/qualification/semantic_canary.py"
    )
    pin = IdentityPin(
        path=_literal_assignment(source, "SEMANTIC_CANARY_ARTIFACT_PATH"),
        sha256=_literal_assignment(source, "SEMANTIC_CANARY_ARTIFACT_SHA256"),
        size_bytes=_literal_assignment(source, "SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES"),
    )
    if pin.path != SEMANTIC_CANARY_ARTIFACT_PATH:
        raise Round6FreezeError("implementation commit changed the canonical semantic-canary path")
    return pin


def _require_live_semantic_canary_matches(pin: IdentityPin) -> None:
    """Bind the committed literals to the canonical bytes produced by the pinned runtime."""

    payload = canonical_semantic_canary_bytes()
    expected = IdentityPin(
        path=SEMANTIC_CANARY_ARTIFACT_PATH,
        sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
        size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    )
    if pin != expected:
        raise Round6FreezeError("semantic-canary authority differs from the live pinned runtime")
    if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
        raise Round6FreezeError(
            "semantic-canary literals do not authenticate the canonical canary bytes"
        )


def _require_live_runtime_matches_commit(
    repo: Path, contract: RuntimeDependencyContract
) -> None:
    """Prevent the imported mutable checkout from interpreting a different contract."""

    paths = tuple(pin.path for pin in contract.dependencies)
    if GENERATOR_PATH not in paths:
        raise Round6FreezeError("implementation commit predates the U7r2 freeze generator")
    for pin in contract.dependencies:
        path = repo / pin.path
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise Round6FreezeError(
                f"runtime dependency {pin.path} is absent from checkout"
            ) from exc
        if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
            raise Round6FreezeError(
                f"mutable checkout dependency {pin.path} differs from implementation commit"
            )


def _require_provider_package_pins(repo: Path, implementation_commit_sha: str) -> None:
    payload = git_show(
        repo, implementation_commit_sha, "lab/experiments/requirements-tinker.txt"
    )
    try:
        pins = tuple(
            line.strip()
            for line in payload.decode("utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )
    except UnicodeDecodeError as exc:
        raise Round6FreezeError("Tinker requirements are not UTF-8") from exc
    expected = ("tinker==0.22.7", "tinker-cookbook==0.4.3")
    if pins != expected:
        raise Round6FreezeError(f"provider package pins differ: {pins!r} != {expected!r}")


def _contrasts() -> tuple[ContrastContract, ...]:
    def coefficients(*pairs: tuple[str, int]) -> tuple[CellCoefficient, ...]:
        return tuple(
            CellCoefficient(cell_id=cell_id, coefficient=value)  # type: ignore[arg-type]
            for cell_id, value in pairs
        )

    return (
        ContrastContract(
            name="candidate_with_scaffold_vs_base_with_scaffold",
            coefficients=coefficients(("B", -1), ("D", 1)),
            role="primary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_one_sided",
            direction="greater",
            isolated_effect=True,
        ),
        ContrastContract(
            name="base_scaffold_effect",
            coefficients=coefficients(("A", -1), ("B", 1)),
            role="secondary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_two_sided",
            direction="two_sided",
            isolated_effect=True,
        ),
        ContrastContract(
            name="candidate_scaffold_effect",
            coefficients=coefficients(("C", -1), ("D", 1)),
            role="secondary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_two_sided",
            direction="two_sided",
            isolated_effect=True,
        ),
        ContrastContract(
            name="candidate_without_scaffold_vs_base_without_scaffold",
            coefficients=coefficients(("A", -1), ("C", 1)),
            role="secondary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_two_sided",
            direction="two_sided",
            isolated_effect=True,
        ),
        ContrastContract(
            name="weights_by_scaffold_interaction",
            coefficients=coefficients(("A", 1), ("B", -1), ("C", -1), ("D", 1)),
            role="descriptive",
            estimator="paired_instance_difference_in_differences",
            test="descriptive_only",
            direction="two_sided",
            isolated_effect=False,
        ),
    )


def _exposure() -> ExposureContract:
    return ExposureContract(
        axis_policies=tuple(
            ExposureAxisPolicy(axis=axis, policy=policy)  # type: ignore[arg-type]
            for axis, policy in (
                ("model_visible_member_id", "permitted_and_enumerated"),
                ("vote_event_id", "permitted_and_enumerated"),
                ("supervised_target_member_id", "forbidden_zero"),
                ("unordered_pair_construction", "forbidden_zero"),
                ("normalized_prompt", "forbidden_zero"),
                ("pair_bound_gold", "forbidden_zero"),
                ("fictional_component", "forbidden_zero"),
            )
        )
    )


def _dependency_hash(contract: RuntimeDependencyContract, path: str) -> str:
    try:
        return next(pin.sha256 for pin in contract.dependencies if pin.path == path)
    except StopIteration as exc:
        raise Round6FreezeError(f"runtime dependency contract omits {path}") from exc


def _assemble_round6_u7r2_freeze(
    *,
    repo: Path,
    implementation_commit_sha: str,
    runtime: RuntimeDependencyContract,
    lineage: AuthenticatedFreezeLineage,
    canary: IdentityPin,
    spec_path: str = EXPERIMENT_SPEC_PATH,
    schedule_path: str = SCHEDULE_PATH,
    smoke_prompt_path: str = SMOKE_PROMPT_PATH,
    smoke_gold_path: str = SMOKE_GOLD_PATH,
) -> BuiltRound6U7r2Freeze:
    """Assemble and self-validate canonical bytes from authenticated inputs."""

    if runtime.implementation_commit_sha != implementation_commit_sha:
        raise Round6FreezeError("runtime closure differs from the requested implementation commit")
    _require_live_semantic_canary_matches(canary)
    prompt_pin = _artifact_pin(lineage.population.prompt_inventory)
    if (
        len(lineage.prompt_inventory_payload) != prompt_pin.size_bytes
        or sha256_bytes(lineage.prompt_inventory_payload) != prompt_pin.sha256
    ):
        raise Round6FreezeError("prompt inventory bytes differ from U3 authority")
    if lineage.smoke_source.candidate_id != lineage.population.answerable_holdout_instance_ids[0]:
        raise Round6FreezeError("smoke derivation did not select the frozen first holdout")
    if lineage.smoke_source.u5_prompt_sha256 != sha256_bytes(lineage.smoke_prompt.encode()):
        raise Round6FreezeError("smoke prompt differs from U5 prompt identity")
    schedule = CounterbalancedScheduleProtocol()
    schedule_bytes = canonical_document_bytes(schedule)
    smoke_prompt_bytes = (lineage.smoke_prompt + "\n").encode("utf-8")
    smoke_gold_bytes = canonical_document_bytes(lineage.smoke_gold)
    tool_surface = ToolSurfaceContract(
        **{name: _dependency_hash(runtime, path) for name, path in _TOOL_PIN_PATHS.items()},
        harness_apparatus_sha256=runtime.harness_apparatus_digest(),
        max_turns=20,
        timeout_seconds=450,
    )
    cells = tuple(
        FactorialCell(
            cell_id=cell_id,  # type: ignore[arg-type]
            weights=weights,  # type: ignore[arg-type]
            scaffold_enabled=scaffold,
            harness_config_sha256=(
                ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH
                if scaffold
                else ROUND6_PAIRWISE_RETRY_HASH
            ),
            tool_surface=tool_surface,
        )
        for cell_id, weights, scaffold in (
            ("A", "base", False),
            ("B", "base", True),
            ("C", "round6_candidate_adapter", False),
            ("D", "round6_candidate_adapter", True),
        )
    )
    spec = Round6ExperimentSpec(
        population=PopulationContract(
            instance_inventory=_artifact_pin(lineage.population.instance_inventory),
            prompt_inventory=prompt_pin,
            dataset_snapshot=_artifact_pin(lineage.population.dataset_snapshot),
            u5_successor_evidence_root=lineage.u5_root,
            u5_successor_portable_bundle=lineage.u5_bundle,
            answerable_instance_ids=lineage.population.answerable_instance_ids,
            ambiguity_twin_instance_ids=lineage.population.ambiguity_twin_instance_ids,
            answerable_holdout_instance_ids=lineage.population.answerable_holdout_instance_ids,
        ),
        cells=cells,  # type: ignore[arg-type]
        contrasts=_contrasts(),
        endpoint=EndpointContract(),
        historical_evidence=HistoricalEvidencePolicy(),
        exposure=_exposure(),
        runtime_dependencies=runtime,
        decoding=DecodingContract(stop_sequences_sha256=sha256_digest((248046,))),
        stages=StageContract(
            deterministic_semantic_canary_authority=canary,
            apparatus_smoke_instance_id=lineage.smoke_source.candidate_id,
            apparatus_smoke_prompt_authority=_pin(smoke_prompt_path, smoke_prompt_bytes),
            apparatus_smoke_gold_authority=_pin(smoke_gold_path, smoke_gold_bytes),
        ),
        randomization=RandomizationContract(
            seed=schedule.seed,
            schedule=_pin(schedule_path, schedule_bytes),
        ),
        retry_stopping=RetryStoppingContract(),
        spend=SpendContract(),
        incidents=IncidentContract(),
        multiplicity=MultiplicityContract(),
        interleaving_cache=InterleavingCacheContract(),
        claim_license=ClaimLicense(),
    )
    spec_bytes = canonical_document_bytes(spec)
    parsed = Round6ExperimentSpec.model_validate_json(spec_bytes)
    if parsed != spec or canonical_document_bytes(parsed) != spec_bytes:
        raise Round6FreezeError("experiment spec failed canonical schema round-trip")
    if load_counterbalanced_schedule_protocol(spec, schedule_bytes) != schedule:
        raise Round6FreezeError("schedule failed canonical loader round-trip")
    entries = compile_counterbalanced_schedule(spec, schedule_bytes)
    if (
        len(entries) != 381
        or tuple(entry.cell_id for entry in entries[:21]) != ("D",) * 21
        or any(entry.population_kind != "ambiguity_twin" for entry in entries[:21])
        or any(entry.population_kind != "answerable" for entry in entries[21:])
    ):
        raise Round6FreezeError("schedule is not the exact 21 D-twin + 360 factorial design")
    load_frozen_confirmatory_instances(spec, lineage.prompt_inventory_payload)
    authority = AuthenticatedSpecAuthority(
        governing_spec_commit_sha=implementation_commit_sha,
        governing_commit_timestamp="2026-07-14T00:00:00Z",
        governing_spec_path=spec_path,
        experiment_spec_file_sha256=sha256_bytes(spec_bytes),
        experiment_spec_semantic_sha256=spec.digest(),
        schedule_path=schedule_path,
        schedule_sha256=sha256_bytes(schedule_bytes),
        repository_tree_sha=runtime.implementation_tree_sha,
    )
    plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_bytes,
        authority=authority,
        base_model_id=BASE_MODEL_ID,
    )
    if plan.schedule_entry_count != 381 or plan.runnable or plan.claim_eligible:
        raise Round6FreezeError("draft compiler did not preserve the exact blocked 381-row plan")
    profile_inputs = Round6U7r2ProfileInputs(
        implementation_commit_sha=implementation_commit_sha,
        experiment_spec=_pin(spec_path, spec_bytes),
        experiment_spec_semantic_sha256=spec.digest(),
        schedule=_pin(schedule_path, schedule_bytes),
        apparatus_smoke_prompt=_pin(smoke_prompt_path, smoke_prompt_bytes),
        apparatus_smoke_gold=_pin(smoke_gold_path, smoke_gold_bytes),
        semantic_canary=canary,
        smoke_source=lineage.smoke_source,
        u3_evidence_commit_sha=lineage.population.evidence_commit_sha,
        u3_root_sha256=lineage.population.root_sha256,
        u3_manifest_sha256=lineage.population.manifest_sha256,
        u3_bundle_sha256=lineage.population.bundle_sha256,
        u5_evidence_commit_sha=lineage.u5_evidence_commit_sha,
        u5_root_sha256=lineage.u5_root_sha256,
        u5_manifest_sha256=lineage.u5_manifest_sha256,
        u5_bundle_sha256=lineage.u5_bundle_sha256,
    )
    profile_inputs_bytes = canonical_document_bytes(profile_inputs)
    if Round6U7r2ProfileInputs.model_validate_json(profile_inputs_bytes) != profile_inputs:
        raise Round6FreezeError("profile inputs failed canonical schema round-trip")
    return BuiltRound6U7r2Freeze(
        spec=spec,
        protocol=schedule,
        profile_inputs=profile_inputs,
        spec_bytes=spec_bytes,
        schedule_bytes=schedule_bytes,
        smoke_prompt_bytes=smoke_prompt_bytes,
        smoke_gold_bytes=smoke_gold_bytes,
        profile_inputs_bytes=profile_inputs_bytes,
    )


def build_round6_u7r2_freeze(
    *,
    repo: Path,
    implementation_commit_sha: str,
    spec_path: str = EXPERIMENT_SPEC_PATH,
    schedule_path: str = SCHEDULE_PATH,
    smoke_prompt_path: str = SMOKE_PROMPT_PATH,
    smoke_gold_path: str = SMOKE_GOLD_PATH,
) -> BuiltRound6U7r2Freeze:
    """Build the freeze only when the current interpreter equals the exact Git runtime."""

    repo = repo.resolve()
    runtime = build_runtime_dependency_contract(repo, implementation_commit_sha)
    _require_live_runtime_matches_commit(repo, runtime)
    _require_provider_package_pins(repo, implementation_commit_sha)
    lineage = authenticate_freeze_lineage(repo)
    canary = semantic_canary_pin_at_commit(repo, implementation_commit_sha)
    _require_live_semantic_canary_matches(canary)
    return _assemble_round6_u7r2_freeze(
        repo=repo,
        implementation_commit_sha=implementation_commit_sha,
        runtime=runtime,
        lineage=lineage,
        canary=canary,
        spec_path=spec_path,
        schedule_path=schedule_path,
        smoke_prompt_path=smoke_prompt_path,
        smoke_gold_path=smoke_gold_path,
    )


def _relative_output(repo: Path, path: Path) -> tuple[Path, str]:
    resolved = path if path.is_absolute() else repo / path
    resolved = resolved.resolve()
    try:
        relative = resolved.relative_to(repo).as_posix()
    except ValueError as exc:
        raise Round6FreezeError("freeze outputs must remain inside the repository") from exc
    normalized = PurePosixPath(relative)
    if relative != normalized.as_posix() or ".." in normalized.parts:
        raise Round6FreezeError("freeze output path is not normalized")
    return resolved, relative


def _atomic_create(path: Path, payload: bytes) -> None:
    """Publish fsynced bytes without ever replacing a concurrent winner."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(raw_tmp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def build_and_write_round6_u7r2_freeze(
    *,
    repo: Path,
    implementation_commit_sha: str,
    spec_path: Path,
    schedule_path: Path,
    smoke_prompt_path: Path,
    smoke_gold_path: Path,
    profile_inputs_path: Path,
    overwrite: bool = False,
) -> BuiltRound6U7r2Freeze:
    repo = repo.resolve()
    outputs = tuple(
        _relative_output(repo, path)
        for path in (
            spec_path,
            schedule_path,
            smoke_prompt_path,
            smoke_gold_path,
            profile_inputs_path,
        )
    )
    absolute = tuple(item[0] for item in outputs)
    relative = tuple(item[1] for item in outputs)
    if relative != _CANONICAL_OUTPUT_PATHS:
        raise Round6FreezeError(
            "freeze outputs must use the exact canonical U7r2 repository paths"
        )
    if len(set(absolute)) != len(absolute):
        raise Round6FreezeError("freeze output paths must be distinct")
    existing = tuple(path for path in absolute if path.exists())
    if existing and not overwrite:
        raise FileExistsError("freeze output already exists: " + ", ".join(map(str, existing)))
    built = build_round6_u7r2_freeze(
        repo=repo,
        implementation_commit_sha=implementation_commit_sha,
        spec_path=outputs[0][1],
        schedule_path=outputs[1][1],
        smoke_prompt_path=outputs[2][1],
        smoke_gold_path=outputs[3][1],
    )
    payloads = (
        built.spec_bytes,
        built.schedule_bytes,
        built.smoke_prompt_bytes,
        built.smoke_gold_bytes,
        built.profile_inputs_bytes,
    )
    for path, payload in zip(absolute, payloads, strict=True):
        if overwrite:
            atomic_write(path, payload)
        else:
            _atomic_create(path, payload)
    return built


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--implementation-commit", required=True)
    parser.add_argument("--spec", type=Path, default=Path(EXPERIMENT_SPEC_PATH))
    parser.add_argument("--schedule", type=Path, default=Path(SCHEDULE_PATH))
    parser.add_argument("--smoke-prompt", type=Path, default=Path(SMOKE_PROMPT_PATH))
    parser.add_argument("--smoke-gold", type=Path, default=Path(SMOKE_GOLD_PATH))
    parser.add_argument("--profile-inputs", type=Path, default=Path(PROFILE_INPUTS_PATH))
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    built = build_and_write_round6_u7r2_freeze(
        repo=args.repo,
        implementation_commit_sha=args.implementation_commit,
        spec_path=args.spec,
        schedule_path=args.schedule,
        smoke_prompt_path=args.smoke_prompt,
        smoke_gold_path=args.smoke_gold,
        profile_inputs_path=args.profile_inputs,
        overwrite=args.overwrite,
    )
    print(
        "U7r2 freeze built: "
        f"spec={sha256_bytes(built.spec_bytes)} "
        f"schedule={sha256_bytes(built.schedule_bytes)} "
        f"profile_inputs={sha256_bytes(built.profile_inputs_bytes)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "AuthenticatedFreezeLineage",
    "BuiltRound6U7r2Freeze",
    "Round6FreezeError",
    "Round6U7r2ProfileInputs",
    "SmokeSourceAuthority",
    "authenticate_freeze_lineage",
    "build_and_write_round6_u7r2_freeze",
    "build_round6_u7r2_freeze",
    "semantic_canary_pin_at_commit",
]
