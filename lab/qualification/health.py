"""Hard U6 population health over exact manifest-declared bytes.

Qualified health never globs, skips, repairs, or trusts persisted verdicts.  The snapshot API is
the analyzer seam: callers provide already-read bytes so a concurrent file change cannot create
a time-of-check/time-of-use gap.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from lab.manifest import RunManifest
from lab.trace import TraceRecord, message_stream_sha256, normalized_file_bytes

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .coverage import (
    REQUESTED_WINDOW,
    TASK_ID,
    CoverageRegistryPaths,
    VerifiedCoverageRegistry,
    load_verified_u5_coverage_registry,
)
from .models import (
    ArtifactRef,
    AuthorityModel,
    ComponentKind,
    ExecutionMode,
    OutcomeKind,
    validate_utc_timestamp,
)
from .replay import ReplayResult, replay_trace
from .store import atomic_write

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
U5_PREDECESSOR_COMMIT = "ab0533df926bf2219d9f606da1955a6a3fd943e2"
_SHA_FIELDS = {"policy_sha256", "sha256", "experiment_spec_sha256", "first_row_dependency_digest"}
_KNOWN_RESULT_SUBTYPES = {
    None,
    "success",
    "timeout",
    "error_max_turns",
    "error_max_budget",
    "error_context_overflow",
    "error_max_tool_calls",
    "error_malformed_exhaustion",
    "error_no_submit",
    "sandbox_infra",
    "agent_infra",
    "model_drift",
    "agent_error_unclassified",
}
_EXPECTED_APPARATUS_EXCLUSIONS = tuple(
    sorted(
        {
            OutcomeKind.APPARATUS_FAILURE.value,
            OutcomeKind.EVALUATOR_VALIDATOR_FAILURE.value,
            OutcomeKind.TOOL_FAILURE.value,
        }
    )
)
_REQUIRED_U6_DEPENDENCY_PATHS = (
    "lab/ablation.py",
    "lab/batch.py",
    "lab/experiments/lift_analysis.py",
    "lab/experiments/sft_corpus.py",
    "lab/graders.py",
    "lab/grounding.py",
    "lab/harness.py",
    "lab/manifest.py",
    "lab/openmodel_driver.py",
    "lab/qualification/admission.py",
    "lab/qualification/canonical.py",
    "lab/qualification/coverage.py",
    "lab/qualification/health.py",
    "lab/qualification/models.py",
    "lab/qualification/outcomes.py",
    "lab/qualification/replay.py",
    "lab/qualification/registry.py",
    "lab/qualification/verify_u5.py",
    "lab/scoring.py",
    "lab/solvers.py",
    "lab/trace.py",
    "lab/run.py",
)


class HealthInputError(RuntimeError):
    pass


def _full_sha(value: str, label: str) -> str:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


def _canonical_nonempty(values: tuple[Any, ...], label: str) -> tuple[Any, ...]:
    if not values or values != tuple(sorted(set(values))):
        raise ValueError(f"{label} must be nonempty, sorted, and unique")
    return values


def pairwise_semantic_entity_keys(params: Mapping[str, Any]) -> tuple[str, str]:
    congress, chamber = params.get("congress"), params.get("chamber")
    people = (params.get("person_a"), params.get("person_b"))
    if any(not isinstance(item, str) or not item for item in (congress, chamber, *people)):
        raise ValueError("pairwise semantic identity requires exact string scope and people")
    if people[0] == people[1]:
        raise ValueError("pairwise semantic identity requires two distinct people")
    return tuple(
        sorted(
            canonical_json_bytes(
                {
                    "chamber": chamber,
                    "congress": congress,
                    "kind": "pairwise_member_vote_universe/v1",
                    "person_id": person,
                }
            ).decode("ascii")
            for person in people
        )
    )  # type: ignore[return-value]


def pairwise_construction_tuple(params: Mapping[str, Any]) -> tuple[str, ...]:
    congress, chamber = params.get("congress"), params.get("chamber")
    person_a, person_b = params.get("person_a"), params.get("person_b")
    if any(
        not isinstance(item, str) or not item for item in (congress, chamber, person_a, person_b)
    ):
        raise ValueError("pairwise construction identity requires exact string scope and people")
    return (TASK_ID, congress, chamber, REQUESTED_WINDOW, person_a, person_b)


class DependencyFileRef(AuthorityModel):
    path: str = Field(min_length=1)
    sha256: str
    size_bytes: int = Field(ge=0)

    @field_validator("path")
    @classmethod
    def _safe_relative_path(cls, value: str) -> str:
        pure = PurePosixPath(value)
        if value != pure.as_posix() or pure.is_absolute() or ".." in pure.parts or ":" in value:
            raise ValueError("dependency path must be a normalized workspace-relative POSIX path")
        return value

    @field_validator("sha256")
    @classmethod
    def _sha(cls, value: str) -> str:
        return _full_sha(value, "dependency sha256")


def u6_load_bearing_dependencies(
    repository_root: Path | None = None,
) -> tuple[DependencyFileRef, ...]:
    """Build the fixed minimum R34 dependency inventory from the executing repository."""

    root = _REPOSITORY_ROOT.resolve()
    supplied = root if repository_root is None else Path(repository_root).resolve()
    if supplied != root:
        raise HealthInputError("cannot inventory U6 dependencies from an alternate repository")
    refs = []
    for relative in _REQUIRED_U6_DEPENDENCY_PATHS:
        payload = normalized_file_bytes(root / relative)
        refs.append(
            DependencyFileRef(
                path=relative,
                sha256=sha256_bytes(payload),
                size_bytes=len(payload),
            )
        )
    return tuple(sorted(refs, key=lambda item: item.path))


class ExpectedRowKey(AuthorityModel):
    file_name: str = Field(min_length=1)
    instance_id: str = Field(min_length=1)
    template_id: Literal["lift.pairwise2_118house"]
    prompt_sha256: str
    params_sha256: str
    grader: Literal["fields", "refusal_correct"]
    is_refusal: bool
    gold: dict[str, int] | Literal["not_in_the_data"]
    refusal_reason: str | None = None
    policy_sha256: str
    repeat: int = Field(ge=0)
    seed: int
    family: str = Field(min_length=1)
    representation: str = Field(min_length=1)
    semantic_entity_keys: tuple[str, ...]
    construction_tuple: tuple[str, ...]
    message_stream_file: str = Field(min_length=1)

    @field_validator("file_name")
    @classmethod
    def _basename(cls, value: str) -> str:
        if Path(value).name != value or not value.endswith(".jsonl"):
            raise ValueError("expected row file must be a JSONL basename")
        return value

    @field_validator("message_stream_file")
    @classmethod
    def _sidecar_basename(cls, value: str) -> str:
        if Path(value).name != value or not value.endswith(".jsonl"):
            raise ValueError("message stream file must be a JSONL basename")
        return value

    @field_validator("prompt_sha256", "params_sha256", "policy_sha256")
    @classmethod
    def _identity_sha(cls, value: str, info) -> str:
        return _full_sha(value, info.field_name)

    @model_validator(mode="after")
    def _task_design(self) -> ExpectedRowKey:
        if self.is_refusal:
            if (
                self.grader != "refusal_correct"
                or self.gold != "not_in_the_data"
                or not self.refusal_reason
            ):
                raise ValueError("refusal row lacks exact refusal grading authority")
        elif (
            self.grader != "fields"
            or not isinstance(self.gold, dict)
            or set(self.gold) != {"agreements", "shared_events"}
            or self.refusal_reason is not None
        ):
            raise ValueError("answerable row lacks exact pairwise grading authority")
        return self

    @field_validator("semantic_entity_keys")
    @classmethod
    def _semantic_keys(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_nonempty(value, "semantic entity keys")

    @field_validator("construction_tuple")
    @classmethod
    def _construction(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or any(not isinstance(item, str) or not item for item in value):
            raise ValueError("construction tuple must contain exact nonempty strings")
        return value

    def sort_key(self) -> tuple[Any, ...]:
        return (
            self.file_name,
            self.instance_id,
            self.template_id,
            self.prompt_sha256,
            self.params_sha256,
            self.grader,
            self.is_refusal,
            canonical_json_bytes(self.gold),
            self.refusal_reason or "",
            self.policy_sha256,
            self.repeat,
            self.seed,
            self.family,
            self.representation,
            self.semantic_entity_keys,
            self.construction_tuple,
            self.message_stream_file,
        )

    def observed_key(self) -> tuple[Any, ...]:
        return (
            self.file_name,
            self.instance_id,
            self.template_id,
            self.policy_sha256,
            self.seed,
        )


class ExpectedArm(AuthorityModel):
    representation: str = Field(min_length=1)
    policy_sha256: str
    model_id: str = Field(min_length=1)
    adapter_id: str | None = None

    @field_validator("policy_sha256")
    @classmethod
    def _policy_sha(cls, value: str) -> str:
        return _full_sha(value, "arm policy_sha256")

    def sort_key(self) -> tuple[str, str, str, str]:
        return (self.representation, self.policy_sha256, self.model_id, self.adapter_id or "")


class SemanticPopulationEntry(AuthorityModel):
    source_row_key: tuple[str | int, ...]
    template_id: Literal["lift.pairwise2_118house"]
    semantic_entity_keys: tuple[str, ...]
    construction_tuple: tuple[str, ...]

    @model_validator(mode="after")
    def _exact_pairwise_identity(self) -> SemanticPopulationEntry:
        if not self.source_row_key or any(isinstance(item, bool) for item in self.source_row_key):
            raise ValueError("semantic ledger source-row key is malformed")
        _canonical_nonempty(self.semantic_entity_keys, "semantic ledger entity keys")
        if not self.construction_tuple:
            raise ValueError("semantic ledger construction tuple is empty")
        return self


class SemanticPopulationLedger(AuthorityModel):
    schema_version: str = "qualification-semantic-population-ledger/v1"
    source_id: str = Field(min_length=1)
    entries: tuple[SemanticPopulationEntry, ...]

    @model_validator(mode="after")
    def _canonical_entries(self) -> SemanticPopulationLedger:
        encoded = tuple(canonical_json_bytes(entry) for entry in self.entries)
        if not encoded or encoded != tuple(sorted(set(encoded))):
            raise ValueError("semantic ledger entries must be nonempty, sorted, and unique")
        return self

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self) + b"\n"


def _canonical_artifact_refs(refs: tuple[ArtifactRef, ...], label: str) -> None:
    keys = tuple((ref.uri, ref.sha256, ref.size_bytes) for ref in refs)
    if keys != tuple(sorted(set(keys))):
        raise ValueError(f"{label} must be sorted and unique")
    if any(ref.size_bytes is None or ref.uri != f"cas://sha256/{ref.sha256}" for ref in refs):
        raise ValueError(f"{label} require exact-size normalized CAS refs")


class TrainingExposureEntry(AuthorityModel):
    representation: str = Field(min_length=1)
    model_id: str = Field(min_length=1)
    adapter_id: str | None = None
    corpus_manifests: tuple[ArtifactRef, ...]
    corpora: tuple[ArtifactRef, ...]
    semantic_ledgers: tuple[ArtifactRef, ...]

    @model_validator(mode="after")
    def _complete_entry(self) -> TrainingExposureEntry:
        _canonical_artifact_refs(self.corpus_manifests, "training corpus manifest refs")
        _canonical_artifact_refs(self.corpora, "training corpus refs")
        _canonical_artifact_refs(self.semantic_ledgers, "training semantic ledger refs")
        if self.adapter_id is None and (
            self.corpus_manifests or self.corpora or self.semantic_ledgers
        ):
            raise ValueError("unadapted representation cannot claim training-corpus exposure")
        if self.adapter_id is not None and (
            not self.corpus_manifests or not self.corpora or not self.semantic_ledgers
        ):
            raise ValueError(
                "adapted representation requires manifests, raw corpora, and semantic ledgers"
            )
        return self

    def sort_key(self) -> tuple[str, str, str]:
        return (self.representation, self.model_id, self.adapter_id or "")


class TrainingExposureInventory(AuthorityModel):
    schema_version: str = "qualification-training-exposure-inventory/v1"
    complete: Literal[True]
    entries: tuple[TrainingExposureEntry, ...]

    @model_validator(mode="after")
    def _canonical_entries(self) -> TrainingExposureInventory:
        keys = tuple(entry.sort_key() for entry in self.entries)
        if not keys or keys != tuple(sorted(set(keys))):
            raise ValueError("training exposure entries must be nonempty, sorted, and unique")
        return self

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self) + b"\n"


def authority_snapshot_name(ref: ArtifactRef) -> str:
    """Deterministic run-local name for a content-addressed qualification input."""

    _canonical_artifact_refs((ref,), "qualification authority ref")
    return f"qualification_authority_{ref.sha256}.json"


def training_authority_from_snapshot(
    protocol: ExpectedPopulationProtocol,
    file_payloads: Mapping[str, bytes],
) -> tuple[bytes, dict[str, bytes], dict[str, bytes], dict[str, bytes]]:
    """Resolve the exact training authority from manifest-snapshotted run-local bytes.

    The protocol and inventory declare the population.  Filenames are a deterministic transport
    convention only; no directory discovery or caller-provided list can add or remove authority.
    """

    inventory_ref = protocol.training_exposure_inventory
    inventory_bytes = file_payloads.get(authority_snapshot_name(inventory_ref), b"")
    try:
        inventory = TrainingExposureInventory.model_validate_json(inventory_bytes)
    except Exception:
        # Let the main auditor emit the canonical malformed-inventory breach.  Without a valid
        # inventory there is intentionally no authority from which to enumerate child artifacts.
        return inventory_bytes, {}, {}, {}
    corpus_manifest_payloads: dict[str, bytes] = {}
    corpus_payloads: dict[str, bytes] = {}
    semantic_payloads: dict[str, bytes] = {}
    for entry in inventory.entries:
        for ref in entry.corpus_manifests:
            payload = file_payloads.get(authority_snapshot_name(ref))
            if payload is not None:
                corpus_manifest_payloads[ref.uri] = payload
        for ref in entry.corpora:
            payload = file_payloads.get(authority_snapshot_name(ref))
            if payload is not None:
                corpus_payloads[ref.uri] = payload
        for ref in entry.semantic_ledgers:
            payload = file_payloads.get(authority_snapshot_name(ref))
            if payload is not None:
                semantic_payloads[ref.uri] = payload
    return inventory_bytes, corpus_manifest_payloads, corpus_payloads, semantic_payloads


class FamilyStructureEntry(AuthorityModel):
    family: str = Field(min_length=1)
    required_representations: tuple[str, ...]
    minimum_instances: int = Field(ge=1)

    @field_validator("required_representations")
    @classmethod
    def _representations(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_nonempty(value, "family required representations")


class FirstRowEvent(AuthorityModel):
    schema_version: str = "qualification-first-row-event/v1"
    run_id: str = Field(min_length=1)
    expected_row_sha256: str
    row_sha256: str
    observed_at: str
    expected_population_sha256: str
    experiment_spec_sha256: str
    dependency_digest: str

    @field_validator(
        "expected_row_sha256",
        "row_sha256",
        "expected_population_sha256",
        "experiment_spec_sha256",
        "dependency_digest",
    )
    @classmethod
    def _event_hashes(cls, value: str, info) -> str:
        return _full_sha(value, info.field_name)

    @field_validator("observed_at")
    @classmethod
    def _observed_at(cls, value: str) -> str:
        return validate_utc_timestamp(value)


class MessageStreamSidecarRow(AuthorityModel):
    schema_version: str = "qualification-message-stream-sidecar/v1"
    run_id: str = Field(min_length=1)
    template_id: Literal["lift.pairwise2_118house"]
    instance_id: str = Field(min_length=1)
    rep: int = Field(ge=0)
    terminal_result_subtype: str | None = None
    trace_row_sha256: str
    message_stream_sha256: str
    message_stream: list[dict[str, Any]]

    @field_validator("terminal_result_subtype")
    @classmethod
    def _terminal_subtype(cls, value: str | None) -> str | None:
        if value not in _KNOWN_RESULT_SUBTYPES:
            raise ValueError("message stream sidecar has an unknown terminal subtype")
        return value

    @field_validator("trace_row_sha256", "message_stream_sha256")
    @classmethod
    def _sidecar_hashes(cls, value: str, info) -> str:
        return _full_sha(value, info.field_name)

    @model_validator(mode="after")
    def _stream_identity(self) -> MessageStreamSidecarRow:
        if self.message_stream_sha256 != message_stream_sha256(self.message_stream):
            raise ValueError("message stream sidecar digest differs from exact stream")
        return self

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self) + b"\n"


class ExpectedPopulationProtocol(AuthorityModel):
    schema_version: str = "qualification-expected-population/v1"
    run_id: str = Field(min_length=1)
    experiment_spec_sha256: str
    declared_files: tuple[str, ...]
    rows: tuple[ExpectedRowKey, ...]
    statistical_unit: Literal["instance_level_majority_of_repetitions"]
    expected_repetitions: int = Field(ge=1)
    pairing_keys: tuple[str, ...]
    expected_arms: tuple[ExpectedArm, ...]
    expected_families: tuple[str, ...]
    expected_representations: tuple[str, ...]
    family_structure: tuple[FamilyStructureEntry, ...]
    missingness_policy: Literal["typed_model_failures_included_apparatus_excluded"]
    apparatus_exclusions: tuple[str, ...]
    pooling_policy: Literal["prohibited", "family_guarded"]
    pooling_justification: str = Field(min_length=1)
    multiplicity_policy: str = Field(min_length=1)
    evaluation_semantic_entity_keys: tuple[str, ...]
    evaluation_construction_tuples: tuple[tuple[str, ...], ...]
    training_exposure_inventory: ArtifactRef
    first_expected_row_sha256: str
    load_bearing_dependencies: tuple[DependencyFileRef, ...]
    first_row_dependency_digest: str

    @field_validator(
        "experiment_spec_sha256", "first_row_dependency_digest", "first_expected_row_sha256"
    )
    @classmethod
    def _hashes(cls, value: str, info) -> str:
        return _full_sha(value, info.field_name)

    @model_validator(mode="after")
    def _complete_frozen_protocol(self) -> ExpectedPopulationProtocol:
        _canonical_nonempty(self.declared_files, "declared files")
        if any(
            Path(name).name != name or not name.endswith(".jsonl") for name in self.declared_files
        ):
            raise ValueError("declared files must be JSONL basenames")
        if not self.rows or tuple(row.sort_key() for row in self.rows) != tuple(
            sorted({row.sort_key() for row in self.rows})
        ):
            raise ValueError("expected rows must be nonempty, sorted, and unique")
        if tuple(sorted({row.file_name for row in self.rows})) != self.declared_files:
            raise ValueError("declared files must exactly equal expected-row files")
        matching_first = [
            row for row in self.rows if sha256_digest(row) == self.first_expected_row_sha256
        ]
        if len(matching_first) != 1:
            raise ValueError("first expected row identity must select exactly one declared row")
        if any(row.repeat >= self.expected_repetitions for row in self.rows):
            raise ValueError("row repeat lies outside expected repetition count")
        arm_keys = tuple(arm.sort_key() for arm in self.expected_arms)
        if not arm_keys or arm_keys != tuple(sorted(set(arm_keys))):
            raise ValueError("expected arms must be nonempty, sorted, and unique")
        expected_arm_pairs = {(arm.representation, arm.policy_sha256) for arm in self.expected_arms}
        if {(row.representation, row.policy_sha256) for row in self.rows} != expected_arm_pairs:
            raise ValueError("expected arms differ from exact row population")
        groups: dict[tuple, set[int]] = defaultdict(set)
        paired_cells: dict[tuple, set[tuple[str, str]]] = defaultdict(set)
        instance_families: dict[str, set[str]] = defaultdict(set)
        for row in self.rows:
            groups[(row.instance_id, row.policy_sha256, row.family, row.representation)].add(
                row.repeat
            )
            paired_cells[(row.instance_id, row.family, row.repeat)].add(
                (row.representation, row.policy_sha256)
            )
            instance_families[row.instance_id].add(row.family)
        expected_repeats = set(range(self.expected_repetitions))
        if any(repeats != expected_repeats for repeats in groups.values()):
            raise ValueError("every logical row group must declare every expected repetition")
        if any(len(families) != 1 for families in instance_families.values()):
            raise ValueError("an instance cannot silently move between families")
        if self.pairing_keys != ("family", "instance_id"):
            raise ValueError("pairing keys must express exact cross-arm instance pairing")
        for label, values in (
            ("expected families", self.expected_families),
            ("expected representations", self.expected_representations),
            ("apparatus exclusions", self.apparatus_exclusions),
            ("evaluation semantic entity keys", self.evaluation_semantic_entity_keys),
            ("evaluation construction tuples", self.evaluation_construction_tuples),
        ):
            _canonical_nonempty(values, label)
        if tuple(sorted({row.family for row in self.rows})) != self.expected_families:
            raise ValueError("expected families differ from row population")
        if (
            tuple(sorted({row.representation for row in self.rows}))
            != self.expected_representations
        ):
            raise ValueError("expected representations differ from row population")
        family_keys = tuple(entry.family for entry in self.family_structure)
        if family_keys != self.expected_families or family_keys != tuple(sorted(set(family_keys))):
            raise ValueError("family structure must enumerate every exact family")
        arms_by_representation: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for arm in self.expected_arms:
            arms_by_representation[arm.representation].add((arm.representation, arm.policy_sha256))
        structure = {entry.family: entry for entry in self.family_structure}
        for (instance_id, family, _repeat), observed_arms in paired_cells.items():
            try:
                required_arms = set().union(
                    *(
                        arms_by_representation[item]
                        for item in structure[family].required_representations
                    )
                )
            except KeyError as exc:
                raise ValueError("family structure references an unknown representation") from exc
            if observed_arms != required_arms:
                raise ValueError(
                    f"paired instance {instance_id!r} lacks an exact required family arm"
                )
        for family, entry in structure.items():
            if (
                len({row.instance_id for row in self.rows if row.family == family})
                < entry.minimum_instances
            ):
                raise ValueError("family population is below its frozen instance floor")
        if self.apparatus_exclusions != _EXPECTED_APPARATUS_EXCLUSIONS:
            raise ValueError("apparatus exclusion policy differs from typed non-model owners")
        _canonical_artifact_refs(
            (self.training_exposure_inventory,), "training exposure inventory ref"
        )
        if (
            tuple(sorted({key for row in self.rows for key in row.semantic_entity_keys}))
            != self.evaluation_semantic_entity_keys
        ):
            raise ValueError("evaluation semantic ledger differs from exact row population")
        if (
            tuple(sorted({row.construction_tuple for row in self.rows}))
            != self.evaluation_construction_tuples
        ):
            raise ValueError("evaluation construction ledger differs from exact row population")
        dependency_keys = tuple(
            (item.path, item.sha256, item.size_bytes) for item in self.load_bearing_dependencies
        )
        if not dependency_keys or dependency_keys != tuple(sorted(set(dependency_keys))):
            raise ValueError("load-bearing dependencies must be nonempty, sorted, and unique")
        if not set(_REQUIRED_U6_DEPENDENCY_PATHS).issubset(
            {item.path for item in self.load_bearing_dependencies}
        ):
            raise ValueError("load-bearing dependency inventory omits required U6 logic")
        if self.first_row_dependency_digest != sha256_digest(self.load_bearing_dependencies):
            raise ValueError("first-row dependency digest differs from exact dependency refs")
        return self

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self) + b"\n"


class CoercionCensusEntry(AuthorityModel):
    policy_sha256: str
    value_type: str
    count: int = Field(ge=1)


class HealthTelemetry(AuthorityModel):
    acknowledged_submits: int = Field(ge=0)
    acknowledgement_persistence_contradictions: int = Field(ge=0)
    tool_error_rows: int = Field(ge=0)
    tail_collapse_rows: int = Field(ge=0)
    total_cost: float = Field(ge=0)
    refused_type_census: tuple[CoercionCensusEntry, ...]


class RowHealthResult(AuthorityModel):
    expected_row_sha256: str | None = None
    observed_row_sha256: str
    replay_sha256: str | None = None
    breaches: tuple[str, ...]


class QualificationHealthArtifact(AuthorityModel):
    schema_version: str = "qualification-run-health/v1"
    run_id: str
    expected_population_sha256: str
    manifest_identity_sha256: str
    expected_rows: int = Field(ge=0)
    observed_rows: int = Field(ge=0)
    healthy: bool
    diagnostic_only: bool
    breaches: tuple[str, ...]
    row_results: tuple[RowHealthResult, ...]
    telemetry: HealthTelemetry

    @model_validator(mode="after")
    def _consistent_verdict(self) -> QualificationHealthArtifact:
        if self.breaches != tuple(sorted(set(self.breaches))):
            raise ValueError("health breaches must be sorted and unique")
        if self.healthy == bool(self.breaches) or (self.diagnostic_only and self.healthy):
            raise ValueError("health verdict disagrees with breaches")
        return self

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self) + b"\n"


def _refused_type(value: Any, *, present: bool) -> str:
    if not present:
        return "missing"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _strict_json(raw: bytes) -> Any:
    def pairs(items):
        keys = [key for key, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate JSON key")
        return dict(items)

    return json.loads(raw, object_pairs_hook=pairs)


def _repository_breaches(protocol: ExpectedPopulationProtocol, root: Path) -> set[str]:
    breaches: set[str] = set()
    for ref in protocol.load_bearing_dependencies:
        path = (root / PurePosixPath(ref.path)).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            breaches.add("alternate_repository_root")
            continue
        if not path.is_file():
            breaches.add("post_first_row_dependency_movement")
            continue
        payload = normalized_file_bytes(path)
        if len(payload) != ref.size_bytes or sha256_bytes(payload) != ref.sha256:
            breaches.add("post_first_row_dependency_movement")
    return breaches


def _empty_telemetry() -> HealthTelemetry:
    return HealthTelemetry(
        acknowledged_submits=0,
        acknowledgement_persistence_contradictions=0,
        tool_error_rows=0,
        tail_collapse_rows=0,
        total_cost=0.0,
        refused_type_census=(),
    )


def _load_message_sidecars(
    protocol: ExpectedPopulationProtocol,
    file_payloads: Mapping[str, bytes],
    breaches: set[str],
) -> dict[tuple[str, str, int], MessageStreamSidecarRow]:
    expected_files = {row.message_stream_file for row in protocol.rows}
    sidecars: dict[tuple[str, str, int], MessageStreamSidecarRow] = {}
    for file_name in sorted(expected_files):
        payload = file_payloads.get(file_name)
        if payload is None:
            breaches.add("missing_message_stream_sidecar")
            continue
        if not payload or not payload.endswith(b"\n"):
            breaches.add("malformed_message_stream_sidecar")
            continue
        for line in payload.splitlines(keepends=True):
            try:
                decoded = _strict_json(line[:-1])
                sidecar = MessageStreamSidecarRow.model_validate_json(canonical_json_bytes(decoded))
                if line != canonical_json_bytes(sidecar) + b"\n":
                    raise ValueError("noncanonical sidecar row")
            except Exception:
                breaches.add("malformed_message_stream_sidecar")
                continue
            key = (file_name, sidecar.instance_id, sidecar.rep)
            if key in sidecars:
                breaches.add("duplicate_message_stream_sidecar")
                continue
            sidecars[key] = sidecar
    expected_keys = {
        (row.message_stream_file, row.instance_id, row.repeat) for row in protocol.rows
    }
    observed_keys = set(sidecars)
    if expected_keys - observed_keys:
        breaches.add("missing_message_stream_sidecar")
    if observed_keys - expected_keys:
        breaches.add("extra_message_stream_sidecar")
    return sidecars


def _audit_payloads_with_verified_registry(
    *,
    manifest: RunManifest,
    file_payloads: dict[str, bytes],
    expected_population_bytes: bytes,
    first_row_event_bytes: bytes,
    coverage_registry: VerifiedCoverageRegistry,
    training_exposure_inventory_bytes: bytes = b"",
    training_corpus_manifest_payloads: dict[str, bytes] | None = None,
    semantic_ledger_payloads: dict[str, bytes] | None = None,
    training_corpus_payloads: dict[str, bytes] | None = None,
    repository_root: Path | None = None,
) -> QualificationHealthArtifact:
    """Audit immutable byte snapshots. No path lookup or permissive population discovery occurs."""

    root = _REPOSITORY_ROOT.resolve()
    training_corpus_manifest_payloads = training_corpus_manifest_payloads or {}
    semantic_ledger_payloads = semantic_ledger_payloads or {}
    training_corpus_payloads = training_corpus_payloads or {}
    breaches: set[str] = set()
    if not isinstance(coverage_registry, VerifiedCoverageRegistry):
        breaches.add("unverified_coverage_registry")
    try:
        manifest.verify_qualification_authority()
    except Exception:
        breaches.add("manifest_authority_invalid")
    supplied_root = root if repository_root is None else Path(repository_root).resolve()
    if supplied_root != root:
        breaches.add("alternate_repository_root")
    protocol: ExpectedPopulationProtocol | None = None
    protocol_sha = sha256_bytes(expected_population_bytes)
    if not expected_population_bytes.endswith(b"\n"):
        breaches.add("noncanonical_expected_population")
    else:
        try:
            protocol = ExpectedPopulationProtocol.model_validate_json(expected_population_bytes)
            if expected_population_bytes != canonical_json_bytes(protocol) + b"\n":
                breaches.add("noncanonical_expected_population")
        except Exception as exc:
            breaches.add(
                "split_invalid" if "split-invalid" in str(exc) else "malformed_expected_population"
            )
    if manifest.execution_mode != ExecutionMode.PRODUCTION:
        breaches.add("nonproduction_manifest")
    if manifest.expected_population_sha256 != protocol_sha:
        breaches.add("expected_population_hash_mismatch")
    if protocol is not None:
        if manifest.run_id != protocol.run_id:
            breaches.add("run_id_mismatch")
        if manifest.experiment_spec_hash != protocol.experiment_spec_sha256:
            breaches.add("experiment_spec_mismatch")
        breaches.update(_repository_breaches(protocol, supplied_root))

    first_row_event: FirstRowEvent | None = None
    if not first_row_event_bytes.endswith(b"\n"):
        breaches.add("missing_or_malformed_first_row_event")
    else:
        try:
            first_row_event = FirstRowEvent.model_validate_json(first_row_event_bytes)
            if first_row_event_bytes != canonical_json_bytes(first_row_event) + b"\n":
                raise ValueError("noncanonical first-row event")
        except Exception:
            breaches.add("missing_or_malformed_first_row_event")
            first_row_event = None
    if first_row_event is not None and protocol is not None:
        if (
            first_row_event.run_id != manifest.run_id
            or first_row_event.expected_row_sha256 != protocol.first_expected_row_sha256
            or first_row_event.expected_population_sha256 != protocol_sha
            or first_row_event.experiment_spec_sha256 != protocol.experiment_spec_sha256
            or first_row_event.dependency_digest != protocol.first_row_dependency_digest
        ):
            breaches.add("first_row_event_mismatch")
    event_name = getattr(manifest, "first_row_event_file", None)
    event_sha = getattr(manifest, "first_row_event_sha256", None)
    if (
        event_name is None
        or event_sha != sha256_bytes(first_row_event_bytes)
        or Path(event_name).name != event_name
    ):
        breaches.add("first_row_event_unbound")

    training_entity_keys: set[str] = set()
    training_construction_tuples: set[tuple[str, ...]] = set()
    inventory: TrainingExposureInventory | None = None
    expected_ledger_refs: dict[str, ArtifactRef] = {}
    expected_raw_corpus_refs: dict[str, ArtifactRef] = {}
    expected_corpus_refs: dict[str, ArtifactRef] = {}
    if protocol is not None:
        ref = protocol.training_exposure_inventory
        try:
            if ref.sha256 != sha256_bytes(
                training_exposure_inventory_bytes
            ) or ref.size_bytes != len(training_exposure_inventory_bytes):
                raise ValueError("training exposure inventory identity differs")
            if not training_exposure_inventory_bytes.endswith(b"\n"):
                raise ValueError("training exposure inventory lacks terminal newline")
            inventory = TrainingExposureInventory.model_validate_json(
                training_exposure_inventory_bytes
            )
            if training_exposure_inventory_bytes != inventory.canonical_bytes():
                raise ValueError("training exposure inventory is noncanonical")
            arm_identities = {
                (arm.representation, arm.model_id, arm.adapter_id) for arm in protocol.expected_arms
            }
            inventory_identities = {
                (entry.representation, entry.model_id, entry.adapter_id)
                for entry in inventory.entries
            }
            if arm_identities != inventory_identities:
                raise ValueError("training exposure inventory differs from exact arms")
            for entry in inventory.entries:
                for item in entry.semantic_ledgers:
                    expected_ledger_refs[item.uri] = item
                for item in entry.corpus_manifests:
                    expected_corpus_refs[item.uri] = item
                for item in entry.corpora:
                    expected_raw_corpus_refs[item.uri] = item
        except Exception:
            breaches.add("malformed_or_hash_divergent_training_exposure_inventory")
    expected_ledger_uris = set(expected_ledger_refs)
    expected_corpus_uris = set(expected_corpus_refs)
    expected_raw_corpus_uris = set(expected_raw_corpus_refs)
    if set(semantic_ledger_payloads) - expected_ledger_uris:
        breaches.add("undeclared_semantic_ledger")
    if expected_ledger_uris - set(semantic_ledger_payloads):
        breaches.add("missing_semantic_ledger")
    if set(training_corpus_manifest_payloads) - expected_corpus_uris:
        breaches.add("undeclared_training_corpus_manifest")
    if expected_corpus_uris - set(training_corpus_manifest_payloads):
        breaches.add("missing_training_corpus_manifest")
    if set(training_corpus_payloads) - expected_raw_corpus_uris:
        breaches.add("undeclared_training_corpus")
    if expected_raw_corpus_uris - set(training_corpus_payloads):
        breaches.add("missing_training_corpus")

    raw_corpus_identities: set[tuple[str, int]] = set()
    manifest_corpus_identities: set[tuple[str, int]] = set()
    manifest_ledger_identities: set[tuple[str, int, str]] = set()
    raw_semantic_entries: set[bytes] = set()
    ledger_semantic_entries: set[bytes] = set()
    ledger_identities: set[tuple[str, int, str]] = set()

    for uri in sorted(expected_corpus_uris & set(training_corpus_manifest_payloads)):
        ref, payload = expected_corpus_refs[uri], training_corpus_manifest_payloads[uri]
        try:
            if ref.size_bytes != len(payload) or ref.sha256 != sha256_bytes(payload):
                raise ValueError("training corpus manifest identity differs")
            if not payload.endswith(b"\n"):
                raise ValueError("training corpus manifest lacks terminal newline")
            decoded = _strict_json(payload[:-1])
            if not isinstance(decoded, dict) or payload != canonical_json_bytes(decoded) + b"\n":
                raise ValueError("training corpus manifest is noncanonical")
            corpus_identity = (decoded["corpus_sha256"], decoded["corpus_size_bytes"])
            if (
                not isinstance(corpus_identity[0], str)
                or not isinstance(corpus_identity[1], int)
                or isinstance(corpus_identity[1], bool)
            ):
                raise ValueError("training corpus identity is malformed")
            manifest_corpus_identities.add(corpus_identity)
            inline = decoded.get("semantic_population_ledger")
            if not isinstance(inline, list) or decoded.get(
                "semantic_population_sha256"
            ) != sha256_bytes(canonical_json_bytes(inline)):
                raise ValueError("inline semantic ledger identity is malformed")
            semantic_artifact = decoded.get("semantic_population_artifact")
            if inline:
                if not isinstance(semantic_artifact, dict):
                    raise ValueError("nonempty semantic ledger lacks an artifact")
                manifest_ledger_identities.add(
                    (
                        semantic_artifact["sha256"],
                        semantic_artifact["size_bytes"],
                        f"training-corpus:{decoded['source_run_id']}",
                    )
                )
            elif semantic_artifact is not None:
                raise ValueError("empty semantic population unexpectedly names an artifact")
        except Exception:
            breaches.add("malformed_or_hash_divergent_training_corpus_manifest")

    for uri in sorted(expected_raw_corpus_uris & set(training_corpus_payloads)):
        ref, payload = expected_raw_corpus_refs[uri], training_corpus_payloads[uri]
        try:
            if ref.size_bytes != len(payload) or ref.sha256 != sha256_bytes(payload):
                raise ValueError("training corpus identity differs")
            if not payload or not payload.endswith(b"\n"):
                raise ValueError("training corpus is empty or torn")
            raw_corpus_identities.add((ref.sha256, len(payload)))
            for line in payload.splitlines(keepends=True):
                decoded = _strict_json(line[:-1])
                if not isinstance(decoded, dict) or line != canonical_json_bytes(decoded) + b"\n":
                    raise ValueError("training corpus row is noncanonical")
                entity_keys = decoded.get("semantic_entity_keys")
                construction = decoded.get("construction_tuple")
                if (
                    not isinstance(entity_keys, list)
                    or not entity_keys
                    or not all(isinstance(item, str) and item for item in entity_keys)
                    or entity_keys != sorted(set(entity_keys))
                    or not isinstance(construction, list)
                    or not construction
                    or not all(isinstance(item, str) and item for item in construction)
                ):
                    raise ValueError("training corpus semantic identity is incomplete")
                training_entity_keys.update(entity_keys)
                training_construction_tuples.add(tuple(construction))
                if decoded.get("template_id") == TASK_ID:
                    entry = SemanticPopulationEntry(
                        source_row_key=tuple(decoded["key"]),
                        template_id=TASK_ID,
                        semantic_entity_keys=tuple(entity_keys),
                        construction_tuple=tuple(construction),
                    )
                    raw_semantic_entries.add(canonical_json_bytes(entry))
        except Exception:
            breaches.add("malformed_or_hash_divergent_training_corpus")

    seen_source_ids: set[str] = set()
    if protocol is not None:
        for uri in sorted(expected_ledger_uris & set(semantic_ledger_payloads)):
            ref, payload = expected_ledger_refs[uri], semantic_ledger_payloads[uri]
            try:
                if ref.size_bytes != len(payload) or ref.sha256 != sha256_bytes(payload):
                    raise ValueError("semantic ledger artifact identity differs")
                if not payload.endswith(b"\n"):
                    raise ValueError("semantic ledger lacks terminal newline")
                ledger = SemanticPopulationLedger.model_validate_json(payload)
                if payload != canonical_json_bytes(ledger) + b"\n":
                    raise ValueError("semantic ledger is noncanonical")
                if ledger.source_id in seen_source_ids:
                    raise ValueError("duplicate semantic ledger source id")
                seen_source_ids.add(ledger.source_id)
                ledger_identities.add((ref.sha256, len(payload), ledger.source_id))
                for entry in ledger.entries:
                    training_entity_keys.update(entry.semantic_entity_keys)
                    training_construction_tuples.add(entry.construction_tuple)
                    ledger_semantic_entries.add(canonical_json_bytes(entry))
            except Exception:
                breaches.add("malformed_or_hash_divergent_semantic_ledger")
        if (
            raw_corpus_identities != manifest_corpus_identities
            or ledger_identities != manifest_ledger_identities
            or raw_semantic_entries != ledger_semantic_entries
        ):
            breaches.add("training_corpus_semantic_linkage_invalid")
        if training_entity_keys & set(protocol.evaluation_semantic_entity_keys):
            breaches.add("split_invalid")
        if training_construction_tuples & set(protocol.evaluation_construction_tuples):
            breaches.add("split_invalid")

    sidecars = (
        _load_message_sidecars(protocol, file_payloads, breaches) if protocol is not None else {}
    )

    manifest_files = tuple(manifest.cell_files)
    if len(manifest_files) != len(set(manifest_files)) or any(
        Path(name).name != name for name in manifest_files
    ):
        breaches.add("invalid_manifest_file_population")
    artifact_hashes = dict(manifest.artifact_file_hashes)
    artifact_sizes = dict(manifest.artifact_file_sizes)
    if set(artifact_hashes) != set(artifact_sizes):
        breaches.add("manifest_artifact_identity_incomplete")
    special_names = {
        name
        for name in (
            manifest.expected_population_file,
            getattr(manifest, "first_row_event_file", None),
        )
        if name is not None
    }
    special_payloads = {
        manifest.expected_population_file: expected_population_bytes,
        getattr(manifest, "first_row_event_file", None): first_row_event_bytes,
    }
    for name in special_names:
        payload = special_payloads[name]
        if artifact_hashes.get(name) != sha256_bytes(payload) or artifact_sizes.get(name) != len(
            payload
        ):
            breaches.add("manifest_artifact_hash_mismatch")
    auxiliary_artifacts = set(artifact_hashes) - special_names
    exact_payload_names = set(manifest_files) | auxiliary_artifacts
    payload_files = tuple(sorted(file_payloads))
    if set(payload_files) - exact_payload_names:
        breaches.add("undeclared_file_payload")
    if exact_payload_names - set(payload_files):
        breaches.add("missing_file_payload")
    for name in sorted(auxiliary_artifacts & set(file_payloads)):
        payload = file_payloads[name]
        if artifact_hashes.get(name) != sha256_bytes(payload) or artifact_sizes.get(name) != len(
            payload
        ):
            breaches.add("manifest_artifact_hash_mismatch")
    if protocol is not None and tuple(sorted(manifest_files)) != protocol.declared_files:
        breaches.add("file_population_mismatch")
    hashes, sizes = dict(manifest.cell_file_hashes), dict(manifest.cell_file_sizes)
    if set(hashes) != set(manifest_files) or set(sizes) != set(manifest_files):
        breaches.add("manifest_file_identity_incomplete")

    expected_by_observed: dict[tuple[Any, ...], ExpectedRowKey] = {}
    expected_arms_by_pair: dict[tuple[str, str], ExpectedArm] = {}
    if protocol is not None:
        expected_arms_by_pair = {
            (arm.representation, arm.policy_sha256): arm for arm in protocol.expected_arms
        }
        for expected in protocol.rows:
            if expected.observed_key() in expected_by_observed:
                breaches.add("ambiguous_expected_row")
            expected_by_observed[expected.observed_key()] = expected
    seen_expected: set[tuple[Any, ...]] = set()
    seen_row_digests: set[str] = set()
    row_results: list[RowHealthResult] = []
    observed_rows = 0
    acknowledged = contradictions = tool_errors = tails = 0
    total_cost = 0.0
    census: Counter[tuple[str, str]] = Counter()
    first_observed_row_sha256: str | None = None
    first_observed_expected_sha256: str | None = None

    for file_name in manifest_files:
        payload = file_payloads.get(file_name)
        if payload is None:
            continue
        if hashes.get(file_name) != sha256_bytes(payload):
            breaches.add("file_hash_mismatch")
        if sizes.get(file_name) != len(payload):
            breaches.add("file_size_mismatch")
        if not payload:
            continue
        if not payload.endswith(b"\n"):
            breaches.add("torn_or_malformed_row")
        for line in payload.splitlines(keepends=True):
            observed_rows += 1
            row_breaches: set[str] = set()
            row_digest = sha256_bytes(line)
            if first_observed_row_sha256 is None:
                first_observed_row_sha256 = sha256_bytes(
                    line[:-1] if line.endswith(b"\n") else line
                )
            if row_digest in seen_row_digests:
                row_breaches.add("duplicate_row")
            seen_row_digests.add(row_digest)
            record: TraceRecord | None = None
            try:
                if not line.endswith(b"\n"):
                    raise ValueError("row lacks terminal newline")
                decoded = _strict_json(line[:-1])
                # TraceRecord contains strict enum-backed U5 fields.  JSON is its wire boundary;
                # model_validate(dict) would reject valid enum strings and create a second,
                # incompatible parser.
                record = TraceRecord.model_validate_json(canonical_json_bytes(decoded))
                if line != canonical_json_bytes(record) + b"\n":
                    row_breaches.update({"noncanonical_row", "malformed_row"})
            except json.JSONDecodeError:
                row_breaches.add("torn_or_malformed_row")
            except Exception:
                row_breaches.add("malformed_row")
            expected: ExpectedRowKey | None = None
            replayed: ReplayResult | None = None
            sidecar: MessageStreamSidecarRow | None = None
            if record is not None:
                if record.trace_schema_version != "u5":
                    row_breaches.add("historical_diagnostic_only")
                if (
                    record.execution_mode != "production"
                    or record.admission_digest != manifest.resolved_qualification_closure_hash
                ):
                    row_breaches.add("claim_ineligible_row")
                if record.solver_kind != "agent":
                    row_breaches.add("claim_ineligible_row")
                if record.result_subtype not in _KNOWN_RESULT_SUBTYPES:
                    row_breaches.add("unknown_result_subtype")
                key = (
                    file_name,
                    record.instance_id,
                    record.template_id,
                    sha256_digest(record.policy),
                    record.seed,
                )
                expected = expected_by_observed.get(key)
                if expected is None or key in seen_expected:
                    row_breaches.add("unexpected_row")
                else:
                    seen_expected.add(key)
                    if first_observed_expected_sha256 is None:
                        first_observed_expected_sha256 = sha256_digest(expected)
                    try:
                        arm = expected_arms_by_pair[
                            (expected.representation, expected.policy_sha256)
                        ]
                        if (
                            record.policy.get("model") != arm.model_id
                            or record.policy.get("adapter_id") != arm.adapter_id
                        ):
                            row_breaches.add("arm_authority_mismatch")
                        if (
                            expected.prompt_sha256 != sha256_digest(record.prompt)
                            or expected.params_sha256 != sha256_digest(record.params)
                            or expected.grader != record.grader
                            or expected.is_refusal != record.is_refusal
                            or expected.gold != record.gold
                            or expected.refusal_reason != record.refusal_reason
                        ):
                            row_breaches.add("task_authority_mismatch")
                        if (
                            not expected.is_refusal
                            and expected.semantic_entity_keys
                            != pairwise_semantic_entity_keys(record.params)
                        ):
                            row_breaches.add("split_invalid")
                        if (
                            not expected.is_refusal
                            and expected.construction_tuple
                            != pairwise_construction_tuple(record.params)
                        ):
                            row_breaches.add("split_invalid")
                    except ValueError:
                        row_breaches.add("split_invalid")
                    sidecar = sidecars.get(
                        (expected.message_stream_file, record.instance_id, expected.repeat)
                    )
                    if (
                        record.message_stream_sha256 is None
                        or sidecar is None
                        or sidecar.run_id != manifest.run_id
                        or sidecar.template_id != record.template_id
                        or sidecar.trace_row_sha256
                        != sha256_bytes(line[:-1] if line.endswith(b"\n") else line)
                        or sidecar.message_stream_sha256 != record.message_stream_sha256
                    ):
                        row_breaches.add("message_stream_sidecar_mismatch")
                try:
                    if sidecar is None:
                        raise ValueError("message stream sidecar is unavailable")
                    replayed = replay_trace(
                        record,
                        coverage_registry=coverage_registry,
                        message_stream=sidecar.message_stream,
                        terminal_result_subtype=sidecar.terminal_result_subtype,
                        declared_gold=expected.gold,
                        declared_grader=expected.grader,
                        declared_is_refusal=expected.is_refusal,
                        declared_refusal_reason=expected.refusal_reason,
                    )
                    acknowledged += replayed.acknowledged_submit_count
                    if not replayed.healthy:
                        row_breaches.add("replay_divergence")
                    if replayed.replayed_outcome.code == "submission_persistence_mismatch" or (
                        "persisted_answer_mismatch" in replayed.divergences
                        and replayed.acknowledged_submit_count
                    ):
                        contradictions += 1
                    if replayed.replayed_outcome.kind == OutcomeKind.TOOL_FAILURE:
                        tool_errors += 1
                    if replayed.replayed_outcome.kind in {
                        OutcomeKind.APPARATUS_FAILURE,
                        OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
                        OutcomeKind.TOOL_FAILURE,
                    }:
                        row_breaches.add("apparatus_incident")
                except Exception:
                    row_breaches.add("replay_error")
                if record.result_subtype in {
                    "timeout",
                    "error_max_turns",
                    "error_max_budget",
                    "error_context_overflow",
                    "error_max_tool_calls",
                }:
                    tails += 1
                if record.cost is not None:
                    if not math.isfinite(record.cost) or record.cost < 0:
                        row_breaches.add("invalid_cost")
                    else:
                        total_cost += record.cost
                policy_sha = sha256_digest(record.policy)
                for step in record.trajectory:
                    if isinstance(step, dict) and step.get("tool") == "submit_answer":
                        args = step.get("arguments")
                        args = args if isinstance(args, dict) else {}
                        census[
                            (
                                policy_sha,
                                _refused_type(args.get("refused"), present="refused" in args),
                            )
                        ] += 1
            breaches.update(row_breaches)
            row_results.append(
                RowHealthResult(
                    expected_row_sha256=sha256_digest(expected) if expected is not None else None,
                    observed_row_sha256=row_digest,
                    replay_sha256=replayed.replay_sha256 if replayed is not None else None,
                    breaches=tuple(sorted(row_breaches)),
                )
            )

    if observed_rows == 0:
        breaches.add("zero_rows")
    if first_row_event is None:
        breaches.add("first_row_boundary_unverified")
    elif (
        first_row_event.row_sha256 != first_observed_row_sha256
        or first_row_event.expected_row_sha256 != first_observed_expected_sha256
    ):
        breaches.add("first_row_event_mismatch")
    if protocol is not None and len(seen_expected) != len(protocol.rows):
        breaches.add("missing_row")
    telemetry = HealthTelemetry(
        acknowledged_submits=acknowledged,
        acknowledgement_persistence_contradictions=contradictions,
        tool_error_rows=tool_errors,
        tail_collapse_rows=tails,
        total_cost=total_cost,
        refused_type_census=tuple(
            CoercionCensusEntry(policy_sha256=policy, value_type=value_type, count=count)
            for (policy, value_type), count in sorted(census.items())
        ),
    )
    diagnostic = bool(
        breaches
        & {
            "post_first_row_dependency_movement",
            "missing_or_malformed_first_row_event",
            "first_row_boundary_unverified",
            "first_row_event_mismatch",
            "first_row_event_unbound",
            "historical_diagnostic_only",
            "alternate_repository_root",
        }
    )
    health_name = getattr(manifest, "qualification_health_file", None)
    stable_artifact_hashes = tuple(
        item for item in manifest.artifact_file_hashes if item[0] != health_name
    )
    stable_artifact_sizes = tuple(
        item for item in manifest.artifact_file_sizes if item[0] != health_name
    )
    stable_manifest_identity = {
        "run_id": manifest.run_id,
        "params": manifest.params,
        "rollout_seed": manifest.rollout_seed,
        "prereg_doc_sha": manifest.prereg_doc_sha,
        "grading_contract_hash": manifest.grading_contract_hash,
        "content_hash": manifest.content_hash,
        "dataset_fingerprint": manifest.dataset_fingerprint,
        "module_hashes": manifest.module_hashes,
        "execution_mode": manifest.execution_mode,
        "qualification_record_hashes": manifest.qualification_record_hashes,
        "experiment_spec_hash": manifest.experiment_spec_hash,
        "expected_population_file": manifest.expected_population_file,
        "expected_population_sha256": manifest.expected_population_sha256,
        "first_row_event_file": getattr(manifest, "first_row_event_file", None),
        "first_row_event_sha256": getattr(manifest, "first_row_event_sha256", None),
        "resolved_qualification_closure_hash": manifest.resolved_qualification_closure_hash,
        "qualification_authority_binding_hash": manifest.qualification_authority_binding_hash,
        "cell_files": manifest.cell_files,
        "cell_file_hashes": manifest.cell_file_hashes,
        "cell_file_sizes": manifest.cell_file_sizes,
        "artifact_file_hashes": stable_artifact_hashes,
        "artifact_file_sizes": stable_artifact_sizes,
    }
    return QualificationHealthArtifact(
        run_id=manifest.run_id,
        expected_population_sha256=protocol_sha,
        # Excludes the subsequently bound health artifact fields to avoid a self-referential
        # digest. Re-audit after bind therefore remains byte-identical.
        manifest_identity_sha256=sha256_digest(stable_manifest_identity),
        expected_rows=len(protocol.rows) if protocol is not None else 0,
        observed_rows=observed_rows,
        healthy=not breaches,
        diagnostic_only=diagnostic,
        breaches=tuple(sorted(breaches)),
        row_results=tuple(row_results),
        telemetry=telemetry,
    )


def audit_qualified_payloads(
    *,
    manifest: RunManifest,
    file_payloads: dict[str, bytes],
    expected_population_bytes: bytes,
    first_row_event_bytes: bytes,
    training_exposure_inventory_bytes: bytes,
    training_corpus_manifest_payloads: dict[str, bytes],
    semantic_ledger_payloads: dict[str, bytes],
    training_corpus_payloads: dict[str, bytes],
    coverage_registry_paths: CoverageRegistryPaths,
    admission_controller,
    admission_decision,
) -> QualificationHealthArtifact:
    """Public snapshot seam: internally verify the one pinned U5 predecessor authority."""

    repo = _REPOSITORY_ROOT.resolve()
    if Path(coverage_registry_paths.repo).resolve() != repo:
        raise HealthInputError("coverage authority points at an alternate repository root")
    if coverage_registry_paths.authority_commit != U5_PREDECESSOR_COMMIT:
        raise HealthInputError("U6 health requires the exact committed U5 predecessor")
    from .admission import AdmissionPurpose, enforce_admission

    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
    )
    request = admission_decision.request
    if (
        request.execution_mode != ExecutionMode.PRODUCTION
        or request.run_id != manifest.run_id
        or request.experiment_spec_hash != manifest.experiment_spec_hash
        or manifest.resolved_qualification_closure_hash != admission_decision.authorization_digest
    ):
        raise HealthInputError("manifest differs from signed confirmatory-analysis authority")
    expected_records = tuple(
        sorted(
            (
                f"{item.component.kind.value}:{item.component.name}@{item.component.version}",
                item.record.sha256,
            )
            for item in request.components
        )
    )
    if manifest.qualification_record_hashes != expected_records:
        raise HealthInputError("manifest qualification records differ from signed authority")
    admitted_refs = {(item.uri, item.sha256, item.size_bytes) for item in request.input_artifacts}
    required_refs = {
        (
            manifest.expected_population_file,
            sha256_bytes(expected_population_bytes),
            len(expected_population_bytes),
        ),
        (
            manifest.first_row_event_file,
            sha256_bytes(first_row_event_bytes),
            len(first_row_event_bytes),
        ),
    }
    if not all(
        any(digest == ref_digest and size == ref_size for _, digest, size in admitted_refs)
        for _, ref_digest, ref_size in required_refs
    ):
        raise HealthInputError("signed authority omits U6 population lifecycle inputs")
    try:
        protocol = ExpectedPopulationProtocol.model_validate_json(expected_population_bytes)
        inventory = TrainingExposureInventory.model_validate_json(training_exposure_inventory_bytes)
    except Exception as exc:
        raise HealthInputError("U6 authority inputs are malformed before admission") from exc
    expected_adapters = {
        entry.adapter_id for entry in inventory.entries if entry.adapter_id is not None
    }
    signed_adapters = {
        item.component.name
        for item in request.components
        if item.component.kind == ComponentKind.MODEL_ADAPTER
    }
    if signed_adapters != expected_adapters:
        raise HealthInputError("training exposure differs from signed adapter qualification")
    authority_refs = [protocol.training_exposure_inventory]
    for entry in inventory.entries:
        authority_refs.extend(entry.corpus_manifests)
        authority_refs.extend(entry.corpora)
        authority_refs.extend(entry.semantic_ledgers)
    if any((ref.uri, ref.sha256, ref.size_bytes) not in admitted_refs for ref in authority_refs):
        raise HealthInputError("signed authority omits training exposure authority")
    registry = load_verified_u5_coverage_registry(
        root_path=coverage_registry_paths.root_path,
        bundle_path=coverage_registry_paths.bundle_path,
        store_path=coverage_registry_paths.store_path,
        repo=repo,
        authority_commit=U5_PREDECESSOR_COMMIT,
    )
    return _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads=file_payloads,
        expected_population_bytes=expected_population_bytes,
        first_row_event_bytes=first_row_event_bytes,
        training_exposure_inventory_bytes=training_exposure_inventory_bytes,
        training_corpus_manifest_payloads=training_corpus_manifest_payloads,
        semantic_ledger_payloads=semantic_ledger_payloads,
        training_corpus_payloads=training_corpus_payloads,
        coverage_registry=registry,
        repository_root=repo,
    )


def audit_qualified_run(
    *,
    manifest_path: Path,
    rows_root: Path,
    expected_population_path: Path,
    first_row_event_path: Path,
    training_exposure_inventory_path: Path,
    training_corpus_manifest_paths: dict[str, Path],
    semantic_ledger_paths: dict[str, Path],
    coverage_registry_paths: CoverageRegistryPaths,
    admission_controller,
    admission_decision,
    training_corpus_paths: dict[str, Path],
) -> QualificationHealthArtifact:
    """Load only explicit manifest/protocol files and exact manifest-declared row bytes."""

    repo = _REPOSITORY_ROOT.resolve()
    if Path(coverage_registry_paths.repo).resolve() != repo:
        raise HealthInputError("coverage authority points at an alternate repository root")
    manifest = RunManifest.model_validate_json(Path(manifest_path).read_bytes())
    expected = Path(expected_population_path).read_bytes()
    if manifest.expected_population_file != Path(expected_population_path).name:
        raise HealthInputError("expected-population path differs from manifest declaration")
    event = Path(first_row_event_path).read_bytes()
    training_inventory = Path(training_exposure_inventory_path).read_bytes()
    if getattr(manifest, "first_row_event_file", None) != Path(first_row_event_path).name:
        raise HealthInputError("first-row event path differs from manifest declaration")
    root = Path(rows_root).resolve()
    payloads = {}
    special_names = {manifest.expected_population_file, manifest.first_row_event_file}
    auxiliary_names = set(dict(manifest.artifact_file_hashes)) - special_names
    for name in [*manifest.cell_files, *sorted(auxiliary_names)]:
        if Path(name).name != name:
            raise HealthInputError("manifest-bound file is not a basename")
        payloads[name] = (root / name).read_bytes()
    semantic_payloads = {
        uri: Path(path).read_bytes() for uri, path in semantic_ledger_paths.items()
    }
    corpus_data_payloads = {
        uri: Path(path).read_bytes() for uri, path in training_corpus_paths.items()
    }
    corpus_payloads = {
        uri: Path(path).read_bytes() for uri, path in training_corpus_manifest_paths.items()
    }
    return audit_qualified_payloads(
        manifest=manifest,
        file_payloads=payloads,
        expected_population_bytes=expected,
        first_row_event_bytes=event,
        training_exposure_inventory_bytes=training_inventory,
        training_corpus_manifest_payloads=corpus_payloads,
        semantic_ledger_payloads=semantic_payloads,
        training_corpus_payloads=corpus_data_payloads,
        coverage_registry_paths=coverage_registry_paths,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )


def write_health_artifact(path: Path, artifact: QualificationHealthArtifact) -> None:
    atomic_write(Path(path), artifact.canonical_bytes())


def health_exit_code(artifact: QualificationHealthArtifact) -> int:
    return 0 if artifact.healthy else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit an exact U6 qualified run population")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--rows-root", type=Path, required=True)
    parser.add_argument("--expected-population", type=Path, required=True)
    parser.add_argument("--first-row-event", type=Path, required=True)
    parser.add_argument("--training-exposure-inventory", type=Path, required=True)
    parser.add_argument(
        "--training-corpus-manifest",
        action="append",
        default=[],
        metavar="URI=PATH",
    )
    parser.add_argument(
        "--training-corpus",
        action="append",
        default=[],
        metavar="URI=PATH",
        help="explicit raw training-corpus authority mapping; may be repeated",
    )
    parser.add_argument(
        "--semantic-ledger",
        action="append",
        default=[],
        metavar="URI=PATH",
        help="explicit semantic-ledger authority mapping; may be repeated",
    )
    parser.add_argument("--coverage-root", type=Path, required=True)
    parser.add_argument("--coverage-bundle", type=Path, required=True)
    parser.add_argument("--coverage-store", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        from .admission import AdmissionPurpose, enforce_admission
        from .operator import load_operator_context

        controller, decision = load_operator_context(
            expected_purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS
        )
        semantic_paths = {}
        decision = enforce_admission(
            controller,
            decision,
            purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        )
        for item in args.semantic_ledger:
            uri, separator, path = item.partition("=")
            if not separator or not uri or not path or uri in semantic_paths:
                raise HealthInputError("semantic ledger arguments must be unique URI=PATH pairs")
            semantic_paths[uri] = Path(path)
        corpus_paths = {}
        for item in args.training_corpus_manifest:
            uri, separator, path = item.partition("=")
            if not separator or not uri or not path or uri in corpus_paths:
                raise HealthInputError(
                    "training corpus manifest arguments must be unique URI=PATH pairs"
                )
            corpus_paths[uri] = Path(path)
        raw_corpus_paths = {}
        for item in args.training_corpus:
            uri, separator, path = item.partition("=")
            if not separator or not uri or not path or uri in raw_corpus_paths:
                raise HealthInputError(
                    "training corpus arguments must be unique URI=PATH pairs"
                )
            raw_corpus_paths[uri] = Path(path)
        artifact = audit_qualified_run(
            manifest_path=args.manifest,
            rows_root=args.rows_root,
            expected_population_path=args.expected_population,
            first_row_event_path=args.first_row_event,
            training_exposure_inventory_path=args.training_exposure_inventory,
            training_corpus_manifest_paths=corpus_paths,
            semantic_ledger_paths=semantic_paths,
            coverage_registry_paths=CoverageRegistryPaths(
                root_path=args.coverage_root,
                bundle_path=args.coverage_bundle,
                store_path=args.coverage_store,
                repo=_REPOSITORY_ROOT,
                authority_commit=U5_PREDECESSOR_COMMIT,
            ),
            admission_controller=controller,
            training_corpus_paths=raw_corpus_paths,
            admission_decision=decision,
        )
    except Exception as exc:
        # Even pre-authentication corruption gets a canonical failing artifact. It is explicitly
        # diagnostic-only and carries no claim of an authenticated run identity.
        failure = QualificationHealthArtifact(
            run_id="unavailable",
            expected_population_sha256=sha256_bytes(b""),
            manifest_identity_sha256=sha256_digest(
                {"error_type": type(exc).__name__, "schema": "pre-artifact-input-failure/v1"}
            ),
            expected_rows=0,
            observed_rows=0,
            healthy=False,
            diagnostic_only=True,
            breaches=("pre_artifact_input_failure",),
            row_results=(),
            telemetry=_empty_telemetry(),
        )
        write_health_artifact(args.output, failure)
        print(
            f"qualification health failed before artifact construction: {type(exc).__name__}: {exc}"
        )
        return 2
    write_health_artifact(args.output, artifact)
    return health_exit_code(artifact)


if __name__ == "__main__":
    raise SystemExit(main())
