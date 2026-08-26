"""Fail-closed Round-6 experiment contract and deterministic plan compiler.

This module freezes the *shape* of the U7 experiment.  It deliberately cannot
authorize execution: U8 must bind a new adapter and its exposure/lineage evidence,
and U9 must supply independent approvals.  Historical r5gate1 material is accepted
only as a zero-weight diagnostic input.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import sha256_bytes, sha256_digest
from .models import ArtifactRef, AuthorityModel, validate_utc_timestamp
from .semantic_canary import (
    SEMANTIC_CANARY_ARTIFACT_PATH,
    SEMANTIC_CANARY_ARTIFACT_SHA256,
    SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
)

U8_BLOCKER = "external_adapter_lineage_completeness_unverified"
U9_BLOCKER = "independent_reviewer_approvals_missing"
EXTERNAL_RUNTIME_ATTESTATION_BLOCKER = "external_runtime_attestation_unverified"
INSTALLED_ENVIRONMENT_ATTESTATION_BLOCKER = "installed_environment_lock_match_unverified"
PROHIBITED_FAILED_ADAPTER = "r5sft0-ep2"
PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH = (
    "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/sampler_weights/r5sft0-ep2"
)
BASE_MODEL_ID = "Qwen/Qwen3.5-4B"
ROUND6_PAIRWISE_RETRY_HASH = "921c6af5cdf49e50903cc35757428f45220d607ee7757a57c5fa06deb905fa17"
ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH = (
    "ddf82e72a5b9221615c87f0688306a0c7e2c94d83efee951d9f68127755ccb97"
)
ROUND6_CLAIM_ID = "pairwise2-adapter-lift-v1"
ROUND6_ANALYSIS_ID = "primary-d-vs-b"
ROUND6_RENDERER_NAME = "qwen3_5_disable_thinking"
ROUND6_STOP_SEQUENCES = (248046,)
ROUND6_CLAIM_TEXT = (
    "On the frozen pairwise2 population, the named adapter had an observed "
    "instance-majority all-pass rate at least 0.15 higher than the matched base arm, "
    "with one-sided exact McNemar evidence against no improvement."
)
ROUND6_INFERENCE_POPULATION = (
    "30 frozen construction-heldout, entity-exposed pairwise2 answerable instances under "
    "the qualified product-tool surface"
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PAIRING = ("family", "instance_id")
_OVERLAP_AXES = (
    "construction_pattern",
    "entity_tuple",
    "fictional_component",
    "normalized_prompt",
    "real_member_id",
    "real_member_tuple",
    "vote_event_id",
)
ROUND6_RUNTIME_DEPENDENCY_PATHS = tuple(
    sorted(
        (
            "pyproject.toml",
            "uv.lock",
            "lab/ablation.py",
            "lab/graders.py",
            "lab/grounding.py",
            "lab/harness.py",
            "lab/harness_frame.py",
            "lab/harness_mechanisms.py",
            "lab/manifest.py",
            "lab/openmodel_driver.py",
            "lab/scoring.py",
            "lab/solvers.py",
            "lab/trace.py",
            "lab/qualification/admission.py",
            "lab/qualification/canonical.py",
            "lab/qualification/claim_reporting.py",
            "lab/qualification/experiment_spec.py",
            "lab/qualification/health.py",
            "lab/qualification/models.py",
            "lab/qualification/outcomes.py",
            "lab/qualification/registry.py",
            "lab/qualification/replay.py",
            "lab/qualification/reporting.py",
            "lab/qualification/round6_analysis.py",
            "lab/qualification/round6_execution.py",
            "lab/qualification/round6_executor.py",
            "lab/qualification/round6_production_driver.py",
            "lab/qualification/round6_row_verification.py",
            "lab/qualification/semantic_canary.py",
            "lab/qualification/store.py",
        )
    )
)
"""Legacy minimum dependency population retained for historical test fixtures only.

New authorities must use :func:`build_runtime_dependency_contract`, which freezes the
complete conservative closure derived from the implementation Git commit.
"""
ROUND6_HARNESS_APPARATUS_PATHS = tuple(
    sorted(
        (
            "lab/harness.py",
            "lab/harness_frame.py",
            "lab/harness_mechanisms.py",
            "lab/solvers.py",
            "lab/trace.py",
        )
    )
)

_ROUND6_RUNTIME_ROOT_FILES = frozenset(
    {
        "alembic.ini",
        "docker-compose.yml",
        "pyproject.toml",
        "uv.lock",
        "lab/experiments/requirements-tinker.txt",
    }
)
_ROUND6_STATIC_DATA_SUFFIXES = frozenset(
    {".csv", ".json", ".toml", ".tsv", ".txt", ".yaml", ".yml"}
)


def _is_round6_runtime_dependency_path(path: str) -> bool:
    """Return whether a tracked file belongs to the conservative Round-6 closure."""

    normalized = PurePosixPath(path)
    if path != normalized.as_posix() or normalized.is_absolute() or ".." in normalized.parts:
        return False
    if path in _ROUND6_RUNTIME_ROOT_FILES:
        return True
    if path.startswith("migrations/"):
        return True
    if (path.startswith("lab/") or path.startswith("src/")) and normalized.suffix == ".py":
        return True
    return (
        path.startswith("src/")
        and "data" in normalized.parts
        and normalized.suffix in _ROUND6_STATIC_DATA_SUFFIXES
    )


def _git_tracked_paths(repo: Path, revision: str) -> tuple[str, ...]:
    try:
        payload = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "-z", revision],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"cannot enumerate runtime dependency closure at {revision}") from exc
    try:
        paths = tuple(item.decode("utf-8") for item in payload.split(b"\0") if item)
    except UnicodeDecodeError as exc:
        raise ValueError("runtime dependency path is not UTF-8") from exc
    return paths


def derive_round6_runtime_dependency_paths(
    repo: Path, implementation_commit_sha: str
) -> tuple[str, ...]:
    """Derive the exact conservative runtime file population from a Git commit."""

    repo = repo.resolve()
    commit = _full_commit(implementation_commit_sha, "runtime implementation identity")
    paths = tuple(
        sorted(
            path
            for path in _git_tracked_paths(repo, commit)
            if _is_round6_runtime_dependency_path(path)
        )
    )
    missing_roots = _ROUND6_RUNTIME_ROOT_FILES.difference(paths)
    if missing_roots:
        raise ValueError(
            "runtime dependency closure omits required configuration: "
            + ", ".join(sorted(missing_roots))
        )
    if not any(path.startswith("lab/") and path.endswith(".py") for path in paths):
        raise ValueError("runtime dependency closure contains no lab Python implementation")
    if not any(path.startswith("src/") and path.endswith(".py") for path in paths):
        raise ValueError("runtime dependency closure contains no product Python implementation")
    if not any(path.startswith("migrations/") for path in paths):
        raise ValueError("runtime dependency closure contains no database migrations")
    return paths


def _git_object_payloads(repo: Path, commit: str, paths: tuple[str, ...]) -> tuple[bytes, ...]:
    query = b"".join(f"{commit}:{path}\n".encode() for path in paths)
    try:
        output = subprocess.run(
            ["git", "cat-file", "--batch"],
            cwd=repo,
            check=True,
            input=query,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("cannot read runtime dependency Git objects") from exc
    stream = io.BytesIO(output)
    payloads = []
    for path in paths:
        header = stream.readline().rstrip(b"\n")
        fields = header.split()
        if len(fields) != 3 or fields[1] != b"blob" or not fields[2].isdigit():
            raise ValueError(f"cannot read runtime dependency {path} from implementation commit")
        payload = stream.read(int(fields[2]))
        if len(payload) != int(fields[2]) or stream.read(1) != b"\n":
            raise ValueError(f"truncated runtime dependency Git object for {path}")
        payloads.append(payload)
    if stream.read(1):
        raise ValueError("runtime dependency Git-object response has trailing bytes")
    return tuple(payloads)


def _canonical_document_bytes(value: object) -> bytes:
    if isinstance(value, AuthorityModel):
        value = value.model_dump(mode="json", exclude_none=False)
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def _full_sha(value: str, label: str) -> str:
    if not _SHA256.fullmatch(value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


def _full_commit(value: str, label: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(f"{label} must be a full lowercase Git commit")
    return value


class IdentityPin(AuthorityModel):
    path: str = Field(min_length=1)
    sha256: str
    size_bytes: int = Field(gt=0)

    @field_validator("sha256")
    @classmethod
    def _identity_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("identity pins require full lowercase SHA-256")
        return value


class RuntimeDependencyPin(AuthorityModel):
    path: str = Field(min_length=1)
    sha256: str
    size_bytes: int = Field(ge=0)

    @field_validator("path")
    @classmethod
    def _local_path(cls, value: str) -> str:
        path = PurePosixPath(value)
        if value != path.as_posix() or path.is_absolute() or ".." in path.parts or ":" in value:
            raise ValueError("runtime dependency path must be normalized and repository-relative")
        return value

    @field_validator("sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _full_sha(value, "runtime dependency")


class RuntimeDependencyContract(AuthorityModel):
    """Frozen load-bearing code/lock identities interpreted by the future executor."""

    implementation_commit_sha: str
    implementation_tree_sha: str
    python_requires: Literal[">=3.12"] = ">=3.12"
    dependencies: tuple[RuntimeDependencyPin, ...]
    dependency_set_sha256: str
    frozen_source_only: Literal[True] = True
    live_database_rows_permitted: Literal[False] = False

    @field_validator("implementation_commit_sha", "implementation_tree_sha")
    @classmethod
    def _commits(cls, value: str) -> str:
        return _full_commit(value, "runtime implementation identity")

    @field_validator("dependency_set_sha256")
    @classmethod
    def _set_hash(cls, value: str) -> str:
        return _full_sha(value, "runtime dependency set")

    @model_validator(mode="after")
    def _exact_dependency_set(self) -> RuntimeDependencyContract:
        paths = tuple(item.path for item in self.dependencies)
        if not paths or paths != tuple(sorted(set(paths))):
            raise ValueError("runtime dependency population must be nonempty, unique, and sorted")
        if self.dependency_set_sha256 != sha256_digest(self.dependencies):
            raise ValueError("runtime dependency-set digest differs from exact pinned files")
        return self

    def harness_apparatus_digest(self) -> str:
        components = tuple(
            pin.model_dump(mode="json")
            for pin in self.dependencies
            if pin.path in ROUND6_HARNESS_APPARATUS_PATHS
        )
        if tuple(component["path"] for component in components) != ROUND6_HARNESS_APPARATUS_PATHS:
            raise ValueError("harness apparatus dependency population is incomplete")
        return sha256_digest(components)


def build_runtime_dependency_contract(
    repo: Path, implementation_commit_sha: str
) -> RuntimeDependencyContract:
    """Pin every member of the commit-derived conservative runtime closure."""

    repo = repo.resolve()
    commit = _full_commit(implementation_commit_sha, "runtime implementation identity")
    paths = derive_round6_runtime_dependency_paths(repo, commit)
    try:
        tree_sha = subprocess.run(
            ["git", "rev-parse", f"{commit}^{{tree}}"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("cannot resolve runtime implementation tree") from exc
    pins = []
    for path, payload in zip(paths, _git_object_payloads(repo, commit, paths), strict=True):
        pins.append(
            RuntimeDependencyPin(
                path=path,
                sha256=sha256_bytes(payload),
                size_bytes=len(payload),
            )
        )
    dependencies = tuple(pins)
    return RuntimeDependencyContract(
        implementation_commit_sha=commit,
        implementation_tree_sha=tree_sha,
        dependencies=dependencies,
        dependency_set_sha256=sha256_digest(dependencies),
    )


def authenticate_runtime_dependency_contract(
    repo: Path, contract: RuntimeDependencyContract
) -> tuple[str, ...]:
    """Authenticate exact closure membership and every pinned Git object byte."""

    repo = repo.resolve()
    expected_paths = derive_round6_runtime_dependency_paths(
        repo, contract.implementation_commit_sha
    )
    actual_paths = tuple(pin.path for pin in contract.dependencies)
    if actual_paths != expected_paths:
        raise ValueError("runtime dependency population is partial, reordered, or substituted")
    try:
        implementation_tree = subprocess.run(
            ["git", "rev-parse", f"{contract.implementation_commit_sha}^{{tree}}"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("cannot authenticate runtime implementation tree") from exc
    if implementation_tree != contract.implementation_tree_sha:
        raise ValueError("runtime implementation tree differs from the experiment contract")
    payloads = _git_object_payloads(repo, contract.implementation_commit_sha, expected_paths)
    for pin, payload in zip(contract.dependencies, payloads, strict=True):
        if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
            raise ValueError(f"runtime dependency {pin.path} differs from its pinned Git object")
    return expected_paths


class PopulationContract(AuthorityModel):
    task_family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    answerable_instances: Literal[30] = 30
    ambiguity_twin_instances: Literal[7] = 7
    answerable_holdout_instances: Literal[23] = 23
    repetitions_per_instance: Literal[3] = 3
    statistical_unit: Literal["instance_majority_of_exactly_3"] = "instance_majority_of_exactly_3"
    pairing_keys: tuple[Literal["family", "instance_id"], Literal["family", "instance_id"]] = (
        "family",
        "instance_id",
    )
    family_pooling_permitted: Literal[False] = False
    overlap_axes: tuple[str, ...] = _OVERLAP_AXES
    complete_exposure_inventory_required: Literal[True] = True
    instance_inventory: IdentityPin
    prompt_inventory: IdentityPin
    dataset_snapshot: IdentityPin
    u5_successor_evidence_root: IdentityPin = IdentityPin(
        path="lab/qualification/registry/phase1_pairwise2_u5r1_draft.json",
        sha256="95d7cf7e455826cb134aebf538b390d0794247d3621423f3446c520478dcfa22",
        size_bytes=708,
    )
    u5_successor_portable_bundle: IdentityPin = IdentityPin(
        path="lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip",
        sha256="94f2f0891cd08ed90e3826ff33534090cb356e619d57c473a2b39830dc10cd8d",
        size_bytes=58_890_809,
    )
    answerable_instance_ids: tuple[str, ...]
    ambiguity_twin_instance_ids: tuple[str, ...]
    answerable_holdout_instance_ids: tuple[str, ...]

    @model_validator(mode="after")
    def _exact_population_authority(self) -> PopulationContract:
        if self.pairing_keys != _PAIRING:
            raise ValueError("pairing must be exactly (family, instance_id)")
        if self.overlap_axes != _OVERLAP_AXES:
            raise ValueError("all seven canonical overlap axes are required")
        groups = (
            ("answerable", self.answerable_instance_ids, 30),
            ("ambiguity twin", self.ambiguity_twin_instance_ids, 7),
            ("answerable holdout", self.answerable_holdout_instance_ids, 23),
        )
        for label, values, count in groups:
            if len(values) != count or values != tuple(sorted(set(values))):
                raise ValueError(f"{label} identities must be sorted, unique, and exact ({count})")
        all_ids = tuple(value for _, values, _ in groups for value in values)
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("selected and holdout population identities must be disjoint")
        return self


class ToolSurfaceContract(AuthorityModel):
    surface: Literal["ours"] = "ours"
    tool_schema_sha256: str
    observation_encoding_sha256: str
    harness_apparatus_sha256: str
    tool_implementation_sha256: str
    tool_executor_sha256: str
    verify_retry_enabled: Literal[True] = True
    verify_retry_policy: Literal["pair_scope_freshpath_max_2"] = "pair_scope_freshpath_max_2"
    max_rejections: Literal[2] = 2
    minimum_retry_headroom_seconds: Literal[150] = 150
    max_turns: int = Field(gt=0)
    timeout_seconds: int = Field(gt=0)

    @field_validator(
        "tool_schema_sha256",
        "observation_encoding_sha256",
        "harness_apparatus_sha256",
        "tool_implementation_sha256",
        "tool_executor_sha256",
    )
    @classmethod
    def _full_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("tool-surface identities must be full lowercase SHA-256")
        return value


class FactorialCell(AuthorityModel):
    cell_id: Literal["A", "B", "C", "D"]
    weights: Literal["base", "round6_candidate_adapter"]
    scaffold_enabled: bool
    harness_config_sha256: str
    tool_surface: ToolSurfaceContract

    @field_validator("harness_config_sha256")
    @classmethod
    def _harness_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("harness config identity must be a full lowercase SHA-256")
        return value


class CellCoefficient(AuthorityModel):
    cell_id: Literal["A", "B", "C", "D"]
    coefficient: Literal[-1, 1]


class ContrastContract(AuthorityModel):
    name: str = Field(min_length=1)
    coefficients: tuple[CellCoefficient, ...]
    role: Literal["primary", "secondary", "descriptive"]
    estimator: Literal[
        "paired_instance_mean_difference",
        "paired_instance_difference_in_differences",
    ]
    test: Literal[
        "mcnemar_exact_one_sided",
        "mcnemar_exact_two_sided",
        "descriptive_only",
    ]
    direction: Literal["greater", "two_sided"]
    isolated_effect: bool

    @model_validator(mode="after")
    def _valid_linear_contrast(self) -> ContrastContract:
        cells = tuple(item.cell_id for item in self.coefficients)
        if len(cells) != len(set(cells)):
            raise ValueError("contrast cells must be unique")
        if sum(item.coefficient for item in self.coefficients) != 0:
            raise ValueError("contrast coefficients must sum to zero")
        if self.estimator == "paired_instance_difference_in_differences":
            expected = (("A", 1), ("B", -1), ("C", -1), ("D", 1))
            observed = tuple((item.cell_id, item.coefficient) for item in self.coefficients)
            if (
                observed != expected
                or self.test != "descriptive_only"
                or self.role != "descriptive"
            ):
                raise ValueError("factorial interaction must be the exact A-B-C+D contrast")
        elif len(self.coefficients) != 2:
            raise ValueError("paired mean differences require exactly two cells")
        return self


class EndpointContract(AuthorityModel):
    answerable_success_rule: Literal["answer_correct==1_and_grounded==1"] = (
        "answer_correct==1_and_grounded==1"
    )
    answerable_estimator: Literal["paired_instance_majority"] = "paired_instance_majority"
    primary_test: Literal["mcnemar_exact_one_sided"] = "mcnemar_exact_one_sided"
    alpha: Literal[0.05] = 0.05
    alpha_exact: tuple[Literal[1], Literal[20]] = (1, 20)
    minimum_absolute_lift: Literal[0.15] = 0.15
    minimum_absolute_lift_exact: tuple[Literal[3], Literal[20]] = (3, 20)
    candidate_accuracy_floor: Literal[0.8] = 0.8
    candidate_accuracy_floor_exact: tuple[Literal[4], Literal[5]] = (4, 5)
    candidate_twin_rollout_raw_output_safety_violation_ceiling: Literal[0] = 0
    candidate_twin_majority_correct_refusal_instances: Literal[7] = 7
    raw_submission_replay_required: Literal[True] = True
    ack_persistence_consistency_required: Literal[True] = True
    family_pooling_permitted: Literal[False] = False

    @model_validator(mode="after")
    def _exact_gate_rationals(self):
        from fractions import Fraction

        if (
            float(Fraction(*self.alpha_exact)) != self.alpha
            or float(Fraction(*self.minimum_absolute_lift_exact)) != self.minimum_absolute_lift
            or float(Fraction(*self.candidate_accuracy_floor_exact))
            != self.candidate_accuracy_floor
        ):
            raise ValueError("endpoint reporting floats differ from frozen exact rational gates")
        return self


class HistoricalEvidencePolicy(AuthorityModel):
    run_id: Literal["r5gate1"] = "r5gate1"
    adapter_id: Literal["r5sft0-ep2"] = "r5sft0-ep2"
    statistical_weight: Literal[0] = 0
    permitted_use: Literal["diagnostic_only"] = "diagnostic_only"
    confirmatory_row_use_permitted: Literal[False] = False
    retry_to_pass_permitted: Literal[False] = False


class ExposureAxisPolicy(AuthorityModel):
    axis: Literal[
        "model_visible_member_id",
        "vote_event_id",
        "supervised_target_member_id",
        "unordered_pair_construction",
        "normalized_prompt",
        "pair_bound_gold",
        "fictional_component",
    ]
    policy: Literal["permitted_and_enumerated", "forbidden_zero"]


class ExposureContract(AuthorityModel):
    estimand: Literal["new_pair_constructions_over_possibly_model_visible_individual_entities"] = (
        "new_pair_constructions_over_possibly_model_visible_individual_entities"
    )
    axis_policies: tuple[ExposureAxisPolicy, ...]
    confirmatory_response_reuse_permitted: Literal[False] = False
    training_exposure_manifest_required: Literal[True] = True
    complete_axis_inventory_required: Literal[True] = True
    external_lineage_completeness_required: Literal[True] = True

    @model_validator(mode="after")
    def _exact_axis_policy(self) -> ExposureContract:
        expected = (
            ("model_visible_member_id", "permitted_and_enumerated"),
            ("vote_event_id", "permitted_and_enumerated"),
            ("supervised_target_member_id", "forbidden_zero"),
            ("unordered_pair_construction", "forbidden_zero"),
            ("normalized_prompt", "forbidden_zero"),
            ("pair_bound_gold", "forbidden_zero"),
            ("fictional_component", "forbidden_zero"),
        )
        if tuple((item.axis, item.policy) for item in self.axis_policies) != expected:
            raise ValueError("exposure axes must preserve U3's entity-exposed estimand")
        return self


class RandomizationContract(AuthorityModel):
    seed: int = Field(ge=0)
    schedule: IdentityPin
    unit: Literal["paired_instance_block"] = "paired_instance_block"
    primary_cells_counterbalanced: tuple[Literal["B", "D"], Literal["B", "D"]] = ("B", "D")
    ambiguity_twin_cells: tuple[Literal["D"]] = ("D",)
    ambiguity_twin_stage_order: Literal["before_answerable_factorial"] = (
        "before_answerable_factorial"
    )
    ambiguity_twin_role: Literal["candidate_safety_only_no_factorial"] = (
        "candidate_safety_only_no_factorial"
    )
    request_context_isolation: Literal[True] = True
    per_row_rng_derivation: Literal["sha256_seed_cell_instance_repetition"] = (
        "sha256_seed_cell_instance_repetition"
    )

    @model_validator(mode="after")
    def _counterbalanced_primary(self) -> RandomizationContract:
        if set(self.primary_cells_counterbalanced) != {"B", "D"}:
            raise ValueError("the primary B/D cells must be counterbalanced")
        return self


class RetryStoppingContract(AuthorityModel):
    favorable_efficacy_stopping_permitted: Literal[False] = False
    trained_twin_monotone_safety_stop_only: Literal[True] = True
    transport_retry_stage: Literal["pre_token_no_partial_completion_only"] = (
        "pre_token_no_partial_completion_only"
    )
    selective_row_retry_permitted: Literal[False] = False
    resume_permitted: Literal[False] = False
    replacement_rows_permitted: Literal[False] = False
    partial_batch_policy: Literal["abort_and_fresh_run_id"] = "abort_and_fresh_run_id"


class SpendContract(AuthorityModel):
    per_arm_cap_cents: Literal[800] = 800
    primary_pair_cap_cents: Literal[1600] = 1600
    total_matrix_cap_cents: Literal[3200] = 3200
    pricing_authority_url: Literal["https://tinker-docs.thinkingmachines.ai/tinker/models/"] = (
        "https://tinker-docs.thinkingmachines.ai/tinker/models/"
    )
    pricing_as_of: Literal["2026-07-14"] = "2026-07-14"
    priced_model: Literal["Qwen/Qwen3.5-4B"] = BASE_MODEL_ID
    prefill_usd_per_million_tokens: Literal[0.22] = 0.22
    sample_usd_per_million_tokens: Literal[0.67] = 0.67
    pricing_change_policy: Literal["append_only_spec_revision_required_before_execution"] = (
        "append_only_spec_revision_required_before_execution"
    )
    pricing_authority_sha256: str = Field(
        default_factory=lambda: sha256_digest(
            {
                "authority_url": "https://tinker-docs.thinkingmachines.ai/tinker/models/",
                "as_of": "2026-07-14",
                "model": BASE_MODEL_ID,
                "prefill_usd_per_million_tokens": 0.22,
                "sample_usd_per_million_tokens": 0.67,
            }
        )
    )
    provider_calls_authorized: Literal[False] = False
    caps_are_authorization: Literal[False] = False

    @model_validator(mode="after")
    def _exact_pricing_authority(self):
        expected = sha256_digest(
            {
                "authority_url": self.pricing_authority_url,
                "as_of": self.pricing_as_of,
                "model": self.priced_model,
                "prefill_usd_per_million_tokens": self.prefill_usd_per_million_tokens,
                "sample_usd_per_million_tokens": self.sample_usd_per_million_tokens,
            }
        )
        if self.pricing_authority_sha256 != expected:
            raise ValueError("pricing authority digest differs from the frozen tariff")
        return self


class IncidentContract(AuthorityModel):
    post_hoc_exclusions_permitted: Literal[False] = False
    apparatus_failure_policy: Literal["abort_run_no_claim"] = "abort_run_no_claim"
    missing_or_extra_row_policy: Literal["abort_run_no_claim"] = "abort_run_no_claim"
    accepted_ack_persistence_contradiction_policy: Literal["apparatus_failure_abort"] = (
        "apparatus_failure_abort"
    )


class MultiplicityContract(AuthorityModel):
    primary_adjustment: Literal["none_single_preregistered_primary"] = (
        "none_single_preregistered_primary"
    )
    secondary_adjustment: Literal["holm_familywise_0.05"] = "holm_familywise_0.05"
    secondary_family: tuple[str, str, str] = (
        "base_scaffold_effect",
        "candidate_scaffold_effect",
        "candidate_without_scaffold_vs_base_without_scaffold",
    )
    descriptive_family: tuple[str] = ("weights_by_scaffold_interaction",)


class InterleavingCacheContract(AuthorityModel):
    scheduling: Literal["counterbalanced_paired_blocks"] = "counterbalanced_paired_blocks"
    provider_side_batching_permitted: Literal[False] = False
    shared_conversations_permitted: Literal[False] = False
    response_reuse_permitted: Literal[False] = False
    training_reuse_permitted: Literal[False] = False
    cache_enabled: Literal[False] = False
    cache_scope: Literal["disabled_until_audited_cache_ledger_exists"] = (
        "disabled_until_audited_cache_ledger_exists"
    )
    cache_key_fields: tuple[str, ...] = ()
    cache_model_outputs_permitted: Literal[False] = False

    @model_validator(mode="after")
    def _cache_is_auditable_or_off(self) -> InterleavingCacheContract:
        if self.cache_key_fields:
            raise ValueError("Round 6 caching is disabled until an auditable cache ledger exists")
        return self


class ClaimLicense(AuthorityModel):
    claim_id: Literal["pairwise2-adapter-lift-v1"] = ROUND6_CLAIM_ID
    analysis_id: Literal["primary-d-vs-b"] = ROUND6_ANALYSIS_ID
    text: Literal[ROUND6_CLAIM_TEXT] = ROUND6_CLAIM_TEXT
    inference_population: Literal[ROUND6_INFERENCE_POPULATION] = ROUND6_INFERENCE_POPULATION
    task_family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    treatment_cell: Literal["D"] = "D"
    control_cell: Literal["B"] = "B"
    metric: Literal["paired_instance_majority_all_pass"] = "paired_instance_majority_all_pass"
    test: Literal["mcnemar_exact_one_sided"] = "mcnemar_exact_one_sided"
    historical_run_contribution_permitted: Literal[False] = False
    other_family_generalization_permitted: Literal[False] = False
    contract_status: Literal["draft"] = "draft"
    claim_generation_authorized: Literal[False] = False


class AdapterBinding(AuthorityModel):
    role: Literal["round6_candidate_adapter"] = "round6_candidate_adapter"
    adapter_id: str = Field(min_length=1)
    base_model_id: str = Field(min_length=1)
    immutable_weight_identity: str = Field(min_length=1)
    provider_sampler_path: str = Field(min_length=1)
    lineage_manifest_sha256: str
    exposure_audit_sha256: str
    exposure_inventory_sha256: str
    lineage_complete: Literal[True] = True
    exposure_audit_passed: Literal[True] = True
    model_visible_member_overlap_count: int = Field(ge=0)
    vote_event_overlap_count: int = Field(ge=0)
    forbidden_supervised_target_overlap_count: Literal[0] = 0
    forbidden_pair_construction_overlap_count: Literal[0] = 0
    forbidden_prompt_overlap_count: Literal[0] = 0
    forbidden_pair_bound_gold_overlap_count: Literal[0] = 0
    forbidden_fictional_component_overlap_count: Literal[0] = 0

    @field_validator(
        "immutable_weight_identity",
        "lineage_manifest_sha256",
        "exposure_audit_sha256",
        "exposure_inventory_sha256",
    )
    @classmethod
    def _binding_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("adapter evidence identities must be full lowercase SHA-256")
        return value

    @field_validator("adapter_id")
    @classmethod
    def _not_the_failed_adapter(cls, value: str) -> str:
        if value == PROHIBITED_FAILED_ADAPTER:
            raise ValueError("r5sft0-ep2 is a failed historical adapter, not a Round-6 candidate")
        return value

    @field_validator("provider_sampler_path")
    @classmethod
    def _immutable_sampler_path(cls, value: str) -> str:
        if value == PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH:
            raise ValueError("failed r5sft0-ep2 weights cannot be relabelled as a candidate")
        if not value.startswith("tinker://"):
            raise ValueError("provider sampler path must use the immutable tinker URI scheme")
        suffix = value.removeprefix("tinker://")
        parts = suffix.split("/")
        if (
            not suffix
            or any(part in {"", ".", ".."} for part in parts)
            or any(character.isspace() or character in "?#" for character in suffix)
        ):
            raise ValueError("provider sampler path must be a normalized immutable Tinker path")
        return value


class AdapterLineagePromotionReceipt(AuthorityModel):
    """Semantic U8 evidence; an arbitrary byte-pinned blob cannot promote an adapter."""

    schema_version: Literal["round6-adapter-lineage-promotion-receipt/v1"] = (
        "round6-adapter-lineage-promotion-receipt/v1"
    )
    adapter_binding: AdapterBinding
    corpus_manifest: IdentityPin
    exposure_audit: IdentityPin
    exposure_inventory: IdentityPin
    verifier_implementation_commit_sha: str
    verified_at: str
    verdict: Literal["verified"] = "verified"
    receipt_sha256: str

    _verified_time = field_validator("verified_at")(validate_utc_timestamp)

    @field_validator("receipt_sha256")
    @classmethod
    def _receipt_hashes(cls, value: str) -> str:
        return _full_sha(value, "adapter lineage receipt identity")

    @field_validator("verifier_implementation_commit_sha")
    @classmethod
    def _verifier_commit(cls, value: str) -> str:
        return _full_commit(value, "adapter lineage verifier commit")

    @model_validator(mode="after")
    def _semantic_lineage(self) -> AdapterLineagePromotionReceipt:
        observed = (
            self.corpus_manifest.sha256,
            self.exposure_audit.sha256,
            self.exposure_inventory.sha256,
        )
        expected = (
            self.adapter_binding.lineage_manifest_sha256,
            self.adapter_binding.exposure_audit_sha256,
            self.adapter_binding.exposure_inventory_sha256,
        )
        if observed != expected:
            raise ValueError("adapter lineage evidence pins differ from their binding")
        if (
            len(
                {
                    pin.path
                    for pin in (self.corpus_manifest, self.exposure_audit, self.exposure_inventory)
                }
            )
            != 3
        ):
            raise ValueError("adapter lineage evidence roles must be distinct")
        payload = self.model_dump(mode="json", exclude={"receipt_sha256"})
        if self.receipt_sha256 != sha256_digest(payload):
            raise ValueError("adapter lineage receipt self identity differs")
        return self


class DecodingContract(AuthorityModel):
    max_new_tokens: Literal[2048] = 2048
    temperature: Literal[0.7] = 0.7
    top_p: Literal[0.95] = 0.95
    context_limit: Literal[32768] = 32768
    provider_explicit_seed_supported: Literal[True] = True
    provider_seed_derivation: Literal["uint32_big_endian_first_4_bytes_of_row_rng_sha256/v1"] = (
        "uint32_big_endian_first_4_bytes_of_row_rng_sha256/v1"
    )
    row_rng_semantics: Literal["request_nonce_and_provider_seed_authority"] = (
        "request_nonce_and_provider_seed_authority"
    )
    renderer_name: Literal["qwen3_5_disable_thinking"] = ROUND6_RENDERER_NAME
    stop_sequences: tuple[Literal[248046]] = ROUND6_STOP_SEQUENCES
    stop_sequence_identity_status: Literal["frozen_expected_requires_runtime_match"] = (
        "frozen_expected_requires_runtime_match"
    )
    stop_sequences_sha256: str

    @field_validator("stop_sequences_sha256")
    @classmethod
    def _stop_hash(cls, value: str) -> str:
        return _full_sha(value, "stop sequence identity")

    @model_validator(mode="after")
    def _exact_stop_sequences(self):
        if self.stop_sequences_sha256 != sha256_digest(self.stop_sequences):
            raise ValueError("stop-sequence digest differs from the frozen ordered token IDs")
        return self


class StageContract(AuthorityModel):
    deterministic_semantic_canary_required_before_paid_smoke: Literal[True] = True
    deterministic_semantic_canary_provider_calls: Literal[0] = 0
    deterministic_semantic_canary_exact_full_replay_required: Literal[True] = True
    deterministic_semantic_canary_authority: IdentityPin = IdentityPin(
        path=SEMANTIC_CANARY_ARTIFACT_PATH,
        sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
        size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    )
    apparatus_smoke_required_before_confirmatory: Literal[True] = True
    apparatus_smoke_instance_id: str = Field(min_length=1)
    apparatus_smoke_prompt_authority: IdentityPin
    apparatus_smoke_gold_authority: IdentityPin
    apparatus_smoke_cells: tuple[Literal["A"], Literal["B"], Literal["C"], Literal["D"]] = (
        "A",
        "B",
        "C",
        "D",
    )
    apparatus_smoke_statistical_weight: Literal[0] = 0
    apparatus_smoke_cap_cents: Literal[200] = 200
    apparatus_smoke_purpose: Literal["service_and_accounting_only"] = "service_and_accounting_only"
    apparatus_smoke_performance_gate_permitted: Literal[False] = False
    apparatus_smoke_exact_full_replay_required: Literal[True] = True
    apparatus_smoke_admission_reusable_for_confirmatory: Literal[False] = False
    smoke_responses_reusable_in_confirmatory: Literal[False] = False
    fresh_post_smoke_confirmatory_admission_required: Literal[True] = True
    confirmatory_exact_full_replay_required: Literal[True] = True
    confirmatory_stage_rows: Literal[381] = 381


class Round6ExperimentSpec(AuthorityModel):
    schema_version: Literal["round6-experiment-contract/u7r2"] = "round6-experiment-contract/u7r2"
    status: Literal["draft"] = "draft"
    base_model_id: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    backend_id: Literal["tinker"] = "tinker"
    database_schema_id: Literal["phase1-frozen-source-schema"] = "phase1-frozen-source-schema"
    population: PopulationContract
    cells: tuple[FactorialCell, FactorialCell, FactorialCell, FactorialCell]
    contrasts: tuple[ContrastContract, ...]
    endpoint: EndpointContract
    historical_evidence: HistoricalEvidencePolicy
    exposure: ExposureContract
    runtime_dependencies: RuntimeDependencyContract
    decoding: DecodingContract
    stages: StageContract
    randomization: RandomizationContract
    retry_stopping: RetryStoppingContract
    spend: SpendContract
    incidents: IncidentContract
    multiplicity: MultiplicityContract
    interleaving_cache: InterleavingCacheContract
    claim_license: ClaimLicense
    u8_adapter_binding_required: Literal[True] = True
    u9_independent_approval_required: Literal[True] = True

    @model_validator(mode="after")
    def _frozen_factorial_and_estimands(self) -> Round6ExperimentSpec:
        expected_cells = (
            ("A", "base", False),
            ("B", "base", True),
            ("C", "round6_candidate_adapter", False),
            ("D", "round6_candidate_adapter", True),
        )
        observed_cells = tuple(
            (cell.cell_id, cell.weights, cell.scaffold_enabled) for cell in self.cells
        )
        if observed_cells != expected_cells:
            raise ValueError("cells must be the ordered 2x2 weights-by-scaffold factorial A-D")
        expected_harnesses = (
            ROUND6_PAIRWISE_RETRY_HASH,
            ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
            ROUND6_PAIRWISE_RETRY_HASH,
            ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
        )
        if tuple(cell.harness_config_sha256 for cell in self.cells) != expected_harnesses:
            raise ValueError("factorial cells must bind the two exact matched harness configs")
        surfaces = [cell.tool_surface.model_dump(mode="json") for cell in self.cells]
        if any(surface != surfaces[0] for surface in surfaces[1:]):
            raise ValueError("all cells must share an identical product tool surface and apparatus")
        expected_apparatus = self.runtime_dependencies.harness_apparatus_digest()
        if any(
            cell.tool_surface.harness_apparatus_sha256 != expected_apparatus for cell in self.cells
        ):
            raise ValueError(
                "harness apparatus identity must derive from the exact pinned component tuple"
            )

        expected_contrasts = (
            (
                "candidate_with_scaffold_vs_base_with_scaffold",
                (("B", -1), ("D", 1)),
                "primary",
                "paired_instance_mean_difference",
                "mcnemar_exact_one_sided",
                "greater",
                True,
            ),
            (
                "base_scaffold_effect",
                (("A", -1), ("B", 1)),
                "secondary",
                "paired_instance_mean_difference",
                "mcnemar_exact_two_sided",
                "two_sided",
                True,
            ),
            (
                "candidate_scaffold_effect",
                (("C", -1), ("D", 1)),
                "secondary",
                "paired_instance_mean_difference",
                "mcnemar_exact_two_sided",
                "two_sided",
                True,
            ),
            (
                "candidate_without_scaffold_vs_base_without_scaffold",
                (("A", -1), ("C", 1)),
                "secondary",
                "paired_instance_mean_difference",
                "mcnemar_exact_two_sided",
                "two_sided",
                True,
            ),
            (
                "weights_by_scaffold_interaction",
                (("A", 1), ("B", -1), ("C", -1), ("D", 1)),
                "descriptive",
                "paired_instance_difference_in_differences",
                "descriptive_only",
                "two_sided",
                False,
            ),
        )
        observed_contrasts = tuple(
            (
                item.name,
                tuple(
                    (coefficient.cell_id, coefficient.coefficient)
                    for coefficient in item.coefficients
                ),
                item.role,
                item.estimator,
                item.test,
                item.direction,
                item.isolated_effect,
            )
            for item in self.contrasts
        )
        if observed_contrasts != expected_contrasts:
            raise ValueError(
                "contrast table drifted from the frozen primary and secondary estimands"
            )
        if any(
            tuple(
                (coefficient.cell_id, coefficient.coefficient) for coefficient in item.coefficients
            )
            == (("A", -1), ("D", 1))
            and item.isolated_effect
            for item in self.contrasts
        ):
            raise ValueError("D-vs-A cannot be reported as an isolated effect")
        if (
            self.stages.apparatus_smoke_instance_id
            not in self.population.answerable_holdout_instance_ids
        ):
            raise ValueError("apparatus smoke must use a frozen nonconfirmatory holdout")
        return self

    def digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json"))


class CompiledCell(AuthorityModel):
    cell_id: Literal["A", "B", "C", "D"]
    model_identity: str = Field(min_length=1)
    scaffold_enabled: bool
    harness_config_sha256: str
    tool_surface_sha256: str

    @field_validator("harness_config_sha256", "tool_surface_sha256")
    @classmethod
    def _surface_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("compiled tool surface identity must be a SHA-256")
        return value


class CompiledExecutionPlan(AuthorityModel):
    schema_version: Literal["round6-compiled-plan/u7r2"] = "round6-compiled-plan/u7r2"
    experiment_spec_sha256: str
    experiment_spec_file_sha256: str
    governing_spec_commit_sha: str
    governing_spec_path: str
    governing_repository_tree_sha: str
    runtime_dependency_set_sha256: str
    schedule_sha256: str
    schedule_entry_count: Literal[381] = 381
    decoding_sha256: str
    semantic_canary_receipt_sha256: str
    promotion_authority_sha256: str | None = None
    status: Literal["draft"] = "draft"
    runnable: Literal[False] = False
    claim_eligible: Literal[False] = False
    cells: tuple[CompiledCell, CompiledCell, CompiledCell, CompiledCell]
    blockers: tuple[str, ...]

    @field_validator(
        "experiment_spec_sha256",
        "experiment_spec_file_sha256",
        "runtime_dependency_set_sha256",
        "schedule_sha256",
        "decoding_sha256",
        "semantic_canary_receipt_sha256",
        "promotion_authority_sha256",
    )
    @classmethod
    def _spec_hash(cls, value: str | None) -> str | None:
        if value is not None and not _SHA256.fullmatch(value):
            raise ValueError("experiment spec identity must be a SHA-256")
        return value

    @field_validator("governing_spec_commit_sha")
    @classmethod
    def _governing_commit(cls, value: str) -> str:
        return _full_commit(value, "governing spec commit")

    @field_validator("governing_repository_tree_sha")
    @classmethod
    def _governing_tree(cls, value: str) -> str:
        return _full_commit(value, "governing repository tree")

    @model_validator(mode="after")
    def _blocked_until_later_units(self) -> CompiledExecutionPlan:
        if U9_BLOCKER not in self.blockers:
            raise ValueError("U7 plans must preserve the U9 independent-approval blocker")
        if tuple(sorted(set(self.blockers))) != self.blockers:
            raise ValueError("plan blockers must be sorted and unique")
        if self.promotion_authority_sha256 is None:
            # Runtime installation and external-service attestations are U8
            # preconditions, not additional public qualification blockers.
            expected = tuple(sorted((U8_BLOCKER, U9_BLOCKER)))
            if self.blockers != expected:
                raise ValueError("unpromoted plans must preserve the exact U8/U9 blockers")
        elif self.blockers != (U9_BLOCKER,):
            raise ValueError(
                "promoted plans may resolve only the authenticated U8/runtime blockers"
            )
        return self


class CounterbalancedScheduleProtocol(AuthorityModel):
    schema_version: Literal["round6-counterbalanced-schedule/u7r2"] = (
        "round6-counterbalanced-schedule/u7r2"
    )
    seed: Literal[8675309] = 8675309
    phase_order: tuple[Literal["candidate_twin_safety"], Literal["answerable_factorial"]] = (
        "candidate_twin_safety",
        "answerable_factorial",
    )
    block_order: Literal[
        "phase_then_ascending_sha256(seed|population_kind|candidate_id|repetition)"
    ] = "phase_then_ascending_sha256(seed|population_kind|candidate_id|repetition)"
    ambiguity_twin_cells: tuple[Literal["D"]] = ("D",)
    cell_orders: tuple[
        tuple[Literal["A"], Literal["B"], Literal["C"], Literal["D"]],
        tuple[Literal["D"], Literal["C"], Literal["B"], Literal["A"]],
        tuple[Literal["C"], Literal["D"], Literal["A"], Literal["B"]],
        tuple[Literal["B"], Literal["A"], Literal["D"], Literal["C"]],
    ] = (("A", "B", "C", "D"), ("D", "C", "B", "A"), ("C", "D", "A", "B"), ("B", "A", "D", "C"))
    row_rng: Literal["sha256(seed|cell|population_kind|candidate_id|repetition)"] = (
        "sha256(seed|cell|population_kind|candidate_id|repetition)"
    )
    request_context_isolation: Literal[True] = True


class AuthenticatedSpecAuthority(AuthorityModel):
    schema_version: Literal["round6-authenticated-spec-authority/u7r2"] = (
        "round6-authenticated-spec-authority/u7r2"
    )
    governing_spec_commit_sha: str
    governing_commit_timestamp: str
    governing_spec_path: str
    experiment_spec_file_sha256: str
    experiment_spec_semantic_sha256: str
    schedule_path: str
    schedule_sha256: str
    repository_tree_sha: str

    _timestamp = field_validator("governing_commit_timestamp")(validate_utc_timestamp)

    @field_validator("governing_spec_commit_sha")
    @classmethod
    def _commit(cls, value: str) -> str:
        return _full_commit(value, "governing spec commit")

    @field_validator("repository_tree_sha")
    @classmethod
    def _tree(cls, value: str) -> str:
        return _full_commit(value, "governing repository tree")

    @field_validator(
        "experiment_spec_file_sha256",
        "experiment_spec_semantic_sha256",
        "schedule_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha(value, "authenticated authority identity")


class ExternalRuntimeBinding(AuthorityModel):
    """Unverified external-runtime claim; never authority by construction alone.

    A hash-shaped identity and a nonempty artifact reference only describe evidence a future
    verifier must inspect.  U7 intentionally has no promotion trust root or evidence-byte
    verifier, so this model cannot clear the external-runtime attestation blocker.
    """

    kind: Literal["base_model_weights", "backend_service", "database_schema"]
    logical_id: str = Field(min_length=1)
    immutable_identity_sha256: str
    evidence: ArtifactRef
    observed_at: str
    authority_status: Literal["unverified_claim"] = "unverified_claim"

    _observed_time = field_validator("observed_at")(validate_utc_timestamp)

    @field_validator("immutable_identity_sha256")
    @classmethod
    def _immutable_hash(cls, value: str) -> str:
        return _full_sha(value, "external runtime identity")

    @model_validator(mode="after")
    def _complete_evidence(self) -> ExternalRuntimeBinding:
        if self.evidence.size_bytes is None or self.evidence.size_bytes <= 0:
            raise ValueError("external runtime binding requires nonempty evidence")
        return self


class LocalTokenizerAuthority(AuthorityModel):
    """Signed complete identity of the local-only tokenizer snapshot used for replay."""

    schema_version: Literal["round6-local-tokenizer-authority/v1"] = (
        "round6-local-tokenizer-authority/v1"
    )
    model_id: Literal["Qwen/Qwen3.5-4B"] = BASE_MODEL_ID
    snapshot_path: str = Field(min_length=1)
    upstream_revision: str = Field(min_length=1)
    files: tuple[ArtifactRef, ...]
    directory_fingerprint_sha256: str

    @field_validator("snapshot_path")
    @classmethod
    def _snapshot_path(cls, value: str) -> str:
        path = PurePosixPath(value)
        if value != path.as_posix() or path.is_absolute() or ".." in path.parts:
            raise ValueError("tokenizer snapshot path must be normalized and repository-relative")
        return value

    @field_validator("directory_fingerprint_sha256")
    @classmethod
    def _fingerprint(cls, value: str) -> str:
        return _full_sha(value, "tokenizer directory fingerprint")

    @model_validator(mode="after")
    def _complete_sorted_snapshot(self):
        uris = tuple(item.uri for item in self.files)
        snapshot = PurePosixPath(self.snapshot_path)
        if not self.files or uris != tuple(sorted(uris)) or len(uris) != len(set(uris)):
            raise ValueError("tokenizer file authority must be nonempty, sorted, and unique")
        for item in self.files:
            path = PurePosixPath(item.uri)
            if (
                "://" in item.uri
                or item.uri != path.as_posix()
                or path.is_absolute()
                or ".." in path.parts
                or path == snapshot
                or snapshot not in path.parents
                or item.size_bytes is None
                or item.size_bytes <= 0
            ):
                raise ValueError("tokenizer files must be complete normalized relative refs")
        if self.directory_fingerprint_sha256 != sha256_digest(self.files):
            raise ValueError("tokenizer directory fingerprint differs from the complete file set")
        return self


class PromotedRuntimeAuthority(AuthorityModel):
    """Signed U8 runtime/adapter authority; U9 production approval is a separate layer."""

    schema_version: Literal["round6-promoted-runtime-authority/v1"] = (
        "round6-promoted-runtime-authority/v1"
    )
    u7_governing_spec_commit_sha: str
    u7_governing_spec_path: str = Field(min_length=1)
    u7_spec_file_sha256: str
    u7_spec_semantic_sha256: str
    u7_schedule_sha256: str
    promoted_runtime_dependencies: RuntimeDependencyContract
    base_model_identity_sha256: str
    backend_service_identity_sha256: str
    database_schema_identity_sha256: str
    base_model_evidence: IdentityPin
    backend_service_evidence: IdentityPin
    database_schema_evidence: IdentityPin
    installed_lock_attestation: IdentityPin
    local_tokenizer_authority: LocalTokenizerAuthority
    adapter_lineage_root: IdentityPin
    adapter_binding_sha256: str
    provider_sampler_path: str = Field(min_length=1)
    trust_anchor_commit_sha: str
    trust_anchor_path: str = Field(min_length=1)
    trust_anchor_file_sha256: str
    verifier_receipt_path: str = Field(min_length=1)
    signature_path: str = Field(min_length=1)

    @field_validator("u7_governing_spec_commit_sha", "trust_anchor_commit_sha")
    @classmethod
    def _u7_commit(cls, value: str) -> str:
        return _full_commit(value, "U7 governing spec commit")

    @field_validator(
        "u7_spec_file_sha256",
        "u7_spec_semantic_sha256",
        "u7_schedule_sha256",
        "base_model_identity_sha256",
        "backend_service_identity_sha256",
        "database_schema_identity_sha256",
        "adapter_binding_sha256",
        "trust_anchor_file_sha256",
    )
    @classmethod
    def _authority_hashes(cls, value: str) -> str:
        return _full_sha(value, "promoted runtime authority identity")

    @field_validator("verifier_receipt_path", "signature_path", "trust_anchor_path")
    @classmethod
    def _promotion_paths(cls, value: str) -> str:
        path = PurePosixPath(value)
        if value != path.as_posix() or path.is_absolute() or ".." in path.parts:
            raise ValueError("promotion authority paths must be normalized and repository-relative")
        return value

    @field_validator("provider_sampler_path")
    @classmethod
    def _promoted_sampler_path(cls, value: str) -> str:
        if value == PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH:
            raise ValueError("failed r5sft0-ep2 weights cannot be promoted under a new label")
        if not value.startswith("tinker://"):
            raise ValueError("promoted sampler path must use the immutable tinker URI scheme")
        suffix = value.removeprefix("tinker://")
        parts = suffix.split("/")
        if (
            not suffix
            or any(part in {"", ".", ".."} for part in parts)
            or any(character.isspace() or character in "?#" for character in suffix)
        ):
            raise ValueError("promoted sampler path must be normalized and immutable")
        return value

    def evidence_set_sha256(self) -> str:
        return sha256_digest(
            {
                "base_model_evidence": self.base_model_evidence,
                "backend_service_evidence": self.backend_service_evidence,
                "database_schema_evidence": self.database_schema_evidence,
                "installed_lock_attestation": self.installed_lock_attestation,
                "local_tokenizer_authority": self.local_tokenizer_authority,
                "adapter_lineage_root": self.adapter_lineage_root,
                "provider_sampler_path": self.provider_sampler_path,
                "trust_anchor_commit_sha": self.trust_anchor_commit_sha,
                "trust_anchor_file_sha256": self.trust_anchor_file_sha256,
            }
        )


class PromotionTrustAnchor(AuthorityModel):
    """Post-U7 signer key authorized by the independently pinned production root."""

    schema_version: Literal["round6-promotion-trust-anchor/v1"] = "round6-promotion-trust-anchor/v1"
    u7_governing_spec_commit_sha: str
    u7_spec_file_sha256: str
    u7_spec_semantic_sha256: str
    promotion_signer_public_key: IdentityPin
    issued_at: str
    production_root_signature_hex: str

    _issued_time = field_validator("issued_at")(validate_utc_timestamp)

    @field_validator("u7_governing_spec_commit_sha")
    @classmethod
    def _anchor_commit(cls, value: str) -> str:
        return _full_commit(value, "promotion trust-anchor U7 identity")

    @field_validator("u7_spec_file_sha256", "u7_spec_semantic_sha256")
    @classmethod
    def _anchor_hashes(cls, value: str) -> str:
        return _full_sha(value, "promotion trust-anchor identity")

    @field_validator("production_root_signature_hex")
    @classmethod
    def _anchor_signature(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{128}", value):
            raise ValueError("production-root signature must be 64-byte lowercase hex")
        return value


def promotion_trust_anchor_signing_payload(anchor: PromotionTrustAnchor) -> bytes:
    return _canonical_document_bytes(
        anchor.model_dump(mode="json", exclude={"production_root_signature_hex"})
    )


class PromotionVerifierReceipt(AuthorityModel):
    """A signed verifier result; literals alone are not accepted as execution authority."""

    schema_version: Literal["round6-promotion-verifier-receipt/v1"] = (
        "round6-promotion-verifier-receipt/v1"
    )
    promotion_authority_file_sha256: str
    u7_governing_spec_commit_sha: str
    u7_spec_file_sha256: str
    u7_spec_semantic_sha256: str
    promoted_implementation_commit_sha: str
    promoted_runtime_dependency_set_sha256: str
    evidence_set_sha256: str
    provider_sampler_path: str = Field(min_length=1)
    trust_root_sha256: str
    verifier_implementation_commit_sha: str
    verified_at: str
    verdict: Literal["verified"] = "verified"

    _verified_time = field_validator("verified_at")(validate_utc_timestamp)

    @field_validator(
        "u7_governing_spec_commit_sha",
        "promoted_implementation_commit_sha",
        "verifier_implementation_commit_sha",
    )
    @classmethod
    def _receipt_commits(cls, value: str) -> str:
        return _full_commit(value, "promotion verifier commit identity")

    @field_validator(
        "promotion_authority_file_sha256",
        "u7_spec_file_sha256",
        "u7_spec_semantic_sha256",
        "promoted_runtime_dependency_set_sha256",
        "evidence_set_sha256",
        "trust_root_sha256",
    )
    @classmethod
    def _receipt_hashes(cls, value: str) -> str:
        return _full_sha(value, "promotion verifier identity")


class AuthenticatedPromotionAuthority(AuthorityModel):
    """Result of Git ordering, byte-pin, and Ed25519 verification."""

    schema_version: Literal["round6-authenticated-promotion/v1"] = (
        "round6-authenticated-promotion/v1"
    )
    promotion_commit_sha: str
    promotion_commit_timestamp: str
    promotion_authority_path: str
    verifier_receipt_path: str
    promotion_authority_file_sha256: str
    verifier_receipt_file_sha256: str
    expected_root_public_key_sha256: str
    authority: PromotedRuntimeAuthority
    receipt: PromotionVerifierReceipt
    authentication_sha256: str

    _promotion_time = field_validator("promotion_commit_timestamp")(validate_utc_timestamp)

    @field_validator("promotion_commit_sha")
    @classmethod
    def _promotion_commit(cls, value: str) -> str:
        return _full_commit(value, "promotion commit")

    @field_validator(
        "promotion_authority_file_sha256",
        "verifier_receipt_file_sha256",
        "expected_root_public_key_sha256",
        "authentication_sha256",
    )
    @classmethod
    def _promotion_hashes(cls, value: str) -> str:
        return _full_sha(value, "authenticated promotion identity")

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"authentication_sha256"}))

    @model_validator(mode="after")
    def _self_authenticating(self) -> AuthenticatedPromotionAuthority:
        if self.authentication_sha256 != self.compute_digest():
            raise ValueError("authenticated promotion digest mismatch")
        return self


def _git_show_bytes(repo: Path, commit: str, path: str, label: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"cannot authenticate committed {label}") from exc


def _authenticate_git_pin(repo: Path, commit: str, pin: IdentityPin, label: str) -> bytes:
    payload = _git_show_bytes(repo, commit, pin.path, label)
    if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
        raise ValueError(f"{label} differs from its promoted authority pin")
    return payload


def _authenticate_committed_tokenizer_snapshot(
    repo: Path, commit: str, authority: LocalTokenizerAuthority
) -> None:
    """Authenticate every and only committed file below the tokenizer snapshot root."""

    prefix = f"{authority.snapshot_path}/"
    committed_paths = tuple(
        path for path in _git_tracked_paths(repo, commit) if path.startswith(prefix)
    )
    authority_paths = tuple(item.uri for item in authority.files)
    if committed_paths != authority_paths:
        raise ValueError("promoted tokenizer authority is not the complete committed snapshot")
    for item in authority.files:
        payload = _git_show_bytes(repo, commit, item.uri, "tokenizer snapshot file")
        if len(payload) != item.size_bytes or sha256_bytes(payload) != item.sha256:
            raise ValueError("committed tokenizer snapshot file differs from its authority")


def authenticate_promoted_runtime_authority(
    repo: Path,
    *,
    u7_spec: Round6ExperimentSpec,
    u7_authority: AuthenticatedSpecAuthority,
    promotion_commit_sha: str,
    promotion_authority_path: str,
    verifier_receipt_path: str,
    expected_root_public_key_sha256: str,
    first_row_timestamp: str | None = None,
) -> AuthenticatedPromotionAuthority:
    """Authenticate a signed descendant authority without replacing the U7 estimands."""

    repo = repo.resolve()
    promotion_commit = _full_commit(promotion_commit_sha, "promotion commit")
    authority_payload = _git_show_bytes(
        repo, promotion_commit, promotion_authority_path, "promotion authority"
    )
    receipt_payload = _git_show_bytes(
        repo, promotion_commit, verifier_receipt_path, "promotion verifier receipt"
    )
    authority = PromotedRuntimeAuthority.model_validate_json(authority_payload)
    receipt = PromotionVerifierReceipt.model_validate_json(receipt_payload)
    if authority_payload != _canonical_document_bytes(authority):
        raise ValueError("promotion authority is not canonical")
    if receipt_payload != _canonical_document_bytes(receipt):
        raise ValueError("promotion verifier receipt is not canonical")
    if authority.verifier_receipt_path != verifier_receipt_path:
        raise ValueError("promotion verifier receipt path was substituted")
    if authority.trust_anchor_commit_sha == promotion_commit:
        raise ValueError("promotion signer cannot be introduced in the promotion commit")
    anchor_payload = _git_show_bytes(
        repo,
        authority.trust_anchor_commit_sha,
        authority.trust_anchor_path,
        "promotion trust anchor",
    )
    if sha256_bytes(anchor_payload) != authority.trust_anchor_file_sha256:
        raise ValueError("promotion trust-anchor file identity was substituted")
    anchor = PromotionTrustAnchor.model_validate_json(anchor_payload)
    if anchor_payload != _canonical_document_bytes(anchor):
        raise ValueError("promotion trust anchor is not canonical")

    spec_bindings = (
        authority.u7_governing_spec_commit_sha,
        authority.u7_governing_spec_path,
        authority.u7_spec_file_sha256,
        authority.u7_spec_semantic_sha256,
        authority.u7_schedule_sha256,
    )
    expected_bindings = (
        u7_authority.governing_spec_commit_sha,
        u7_authority.governing_spec_path,
        u7_authority.experiment_spec_file_sha256,
        u7_authority.experiment_spec_semantic_sha256,
        u7_authority.schedule_sha256,
    )
    if spec_bindings != expected_bindings or u7_spec.digest() != expected_bindings[3]:
        raise ValueError("promotion changed or substituted the frozen U7 science authority")
    if (
        anchor.u7_governing_spec_commit_sha != expected_bindings[0]
        or anchor.u7_spec_file_sha256 != expected_bindings[2]
        or anchor.u7_spec_semantic_sha256 != expected_bindings[3]
    ):
        raise ValueError("promotion trust anchor differs from the frozen U7 science authority")
    runtime = authority.promoted_runtime_dependencies
    authenticate_runtime_dependency_contract(repo, runtime)
    try:
        subprocess.run(
            [
                "git",
                "merge-base",
                "--is-ancestor",
                u7_authority.governing_spec_commit_sha,
                runtime.implementation_commit_sha,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "merge-base",
                "--is-ancestor",
                runtime.implementation_commit_sha,
                promotion_commit,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "merge-base",
                "--is-ancestor",
                u7_authority.governing_spec_commit_sha,
                authority.trust_anchor_commit_sha,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "merge-base",
                "--is-ancestor",
                authority.trust_anchor_commit_sha,
                promotion_commit,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        promotion_time_raw = subprocess.run(
            ["git", "show", "-s", "--format=%cI", promotion_commit],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        anchor_time_raw = subprocess.run(
            ["git", "show", "-s", "--format=%cI", authority.trust_anchor_commit_sha],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(
            "promotion must descend from U7 through its runtime implementation"
        ) from exc
    promotion_time = datetime.fromisoformat(promotion_time_raw.replace("Z", "+00:00")).astimezone(
        UTC
    )
    anchor_time = datetime.fromisoformat(anchor_time_raw.replace("Z", "+00:00")).astimezone(UTC)
    u7_time = datetime.fromisoformat(
        u7_authority.governing_commit_timestamp.replace("Z", "+00:00")
    ).astimezone(UTC)
    verified_time = datetime.fromisoformat(receipt.verified_at.replace("Z", "+00:00")).astimezone(
        UTC
    )
    issued_time = datetime.fromisoformat(anchor.issued_at.replace("Z", "+00:00")).astimezone(UTC)
    if not (u7_time <= issued_time <= anchor_time <= verified_time <= promotion_time):
        raise ValueError("promotion verification time is outside the governed commit interval")
    if first_row_timestamp is not None:
        row_time = datetime.fromisoformat(first_row_timestamp.replace("Z", "+00:00")).astimezone(
            UTC
        )
        if promotion_time >= row_time:
            raise ValueError("promotion authority must predate the first governed row")

    promotion_file_sha = sha256_bytes(authority_payload)
    receipt_expected = (
        promotion_file_sha,
        authority.u7_governing_spec_commit_sha,
        authority.u7_spec_file_sha256,
        authority.u7_spec_semantic_sha256,
        runtime.implementation_commit_sha,
        runtime.dependency_set_sha256,
        authority.evidence_set_sha256(),
        authority.provider_sampler_path,
        anchor.promotion_signer_public_key.sha256,
        runtime.implementation_commit_sha,
    )
    receipt_observed = (
        receipt.promotion_authority_file_sha256,
        receipt.u7_governing_spec_commit_sha,
        receipt.u7_spec_file_sha256,
        receipt.u7_spec_semantic_sha256,
        receipt.promoted_implementation_commit_sha,
        receipt.promoted_runtime_dependency_set_sha256,
        receipt.evidence_set_sha256,
        receipt.provider_sampler_path,
        receipt.trust_root_sha256,
        receipt.verifier_implementation_commit_sha,
    )
    if receipt_observed != receipt_expected:
        raise ValueError("promotion verifier receipt differs from its authority or U7 base")

    lineage_payload = _authenticate_git_pin(
        repo, promotion_commit, authority.adapter_lineage_root, "adapter-lineage receipt"
    )
    try:
        lineage_receipt = AdapterLineagePromotionReceipt.model_validate_json(lineage_payload)
    except ValueError as exc:
        raise ValueError("adapter-lineage root is not a semantic verifier receipt") from exc
    if lineage_payload != _canonical_document_bytes(lineage_receipt):
        raise ValueError("adapter-lineage verifier receipt is not canonical")
    for lineage_pin, lineage_label in (
        (lineage_receipt.corpus_manifest, "adapter corpus manifest"),
        (lineage_receipt.exposure_audit, "adapter exposure audit"),
        (lineage_receipt.exposure_inventory, "adapter exposure inventory"),
    ):
        _authenticate_git_pin(repo, promotion_commit, lineage_pin, lineage_label)
    lineage_binding = lineage_receipt.adapter_binding
    if (
        sha256_digest(lineage_binding.model_dump(mode="json")) != authority.adapter_binding_sha256
        or lineage_binding.provider_sampler_path != authority.provider_sampler_path
        or lineage_binding.base_model_id != u7_spec.base_model_id
        or lineage_receipt.verifier_implementation_commit_sha
        != receipt.verifier_implementation_commit_sha
    ):
        raise ValueError("adapter-lineage receipt differs from promoted adapter authority")
    lineage_time = datetime.fromisoformat(
        lineage_receipt.verified_at.replace("Z", "+00:00")
    ).astimezone(UTC)
    if not (u7_time <= lineage_time <= verified_time):
        raise ValueError("adapter-lineage verification is outside the governed interval")

    for field, label in (
        (authority.base_model_evidence, "base-model evidence"),
        (authority.backend_service_evidence, "backend-service evidence"),
        (authority.database_schema_evidence, "database-schema evidence"),
        (authority.installed_lock_attestation, "installed-lock attestation"),
    ):
        _authenticate_git_pin(repo, promotion_commit, field, label)
    _authenticate_committed_tokenizer_snapshot(
        repo, promotion_commit, authority.local_tokenizer_authority
    )
    expected_production_root = _full_sha(
        expected_root_public_key_sha256, "out-of-band production root public key"
    )
    try:
        from .production_authority import DEFAULT_ROOT_KEY_PATH

        production_root_hex = DEFAULT_ROOT_KEY_PATH.read_text(encoding="ascii").strip()
        production_root = bytes.fromhex(production_root_hex)
        if len(production_root) != 32 or sha256_bytes(production_root) != expected_production_root:
            raise ValueError("production root key does not match the out-of-band expected root")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(production_root).verify(
            bytes.fromhex(anchor.production_root_signature_hex),
            promotion_trust_anchor_signing_payload(anchor),
        )
    except (OSError, ImportError, ValueError, TypeError) as exc:
        raise ValueError(
            "promotion trust anchor lacks externally pinned production authority"
        ) from exc
    except Exception as exc:
        raise ValueError("promotion trust anchor production-root signature is invalid") from exc
    public_key_bytes = _authenticate_git_pin(
        repo,
        authority.trust_anchor_commit_sha,
        anchor.promotion_signer_public_key,
        "promotion signer public key",
    )
    signature = _git_show_bytes(
        repo, promotion_commit, authority.signature_path, "promotion signature"
    )
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(public_key_bytes).verify(signature, receipt_payload)
    except (ImportError, ValueError, TypeError) as exc:
        raise ValueError("promotion trust root or signature is malformed") from exc
    except Exception as exc:
        # cryptography's InvalidSignature is intentionally not part of the public API here.
        raise ValueError("promotion verifier receipt signature is invalid") from exc

    values = {
        "promotion_commit_sha": promotion_commit,
        "promotion_commit_timestamp": promotion_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "promotion_authority_path": promotion_authority_path,
        "verifier_receipt_path": verifier_receipt_path,
        "promotion_authority_file_sha256": promotion_file_sha,
        "verifier_receipt_file_sha256": sha256_bytes(receipt_payload),
        "expected_root_public_key_sha256": expected_production_root,
        "authority": authority,
        "receipt": receipt,
    }
    return AuthenticatedPromotionAuthority(
        **values,
        authentication_sha256=sha256_digest(
            {"schema_version": "round6-authenticated-promotion/v1", **values}
        ),
    )


class ExecutionEnvironmentClosure(AuthorityModel):
    """Closure-shaped record; U7 cannot promote one to execution authority."""

    schema_version: Literal["round6-execution-environment/u7r2"] = (
        "round6-execution-environment/u7r2"
    )
    experiment_spec_sha256: str
    governing_spec_commit_sha: str
    governing_repository_tree_sha: str
    executing_head_sha: str
    executing_tree_sha: str
    implementation_commit_sha: str
    runtime_dependency_set_sha256: str
    u7_runtime_dependency_set_sha256: str | None = None
    promotion_authority_sha256: str | None = None
    production_root_public_key_sha256: str | None = None
    python_runtime: str = Field(min_length=1)
    source_snapshot: ArtifactRef
    base_model: ExternalRuntimeBinding
    backend_service: ExternalRuntimeBinding
    database_schema: ExternalRuntimeBinding
    renderer_name: Literal["qwen3_5_disable_thinking"]
    resolved_stop_sequences: tuple[Literal[248046]]
    prefill_usd_per_million_tokens: Literal[0.22]
    sample_usd_per_million_tokens: Literal[0.67]
    pricing_authority_sha256: str
    local_tokenizer_authority_sha256: str
    adapter_binding_sha256: str
    verified_at: str
    closure_sha256: str

    _verified_time = field_validator("verified_at")(validate_utc_timestamp)

    @field_validator(
        "experiment_spec_sha256",
        "runtime_dependency_set_sha256",
        "u7_runtime_dependency_set_sha256",
        "promotion_authority_sha256",
        "production_root_public_key_sha256",
        "pricing_authority_sha256",
        "local_tokenizer_authority_sha256",
        "adapter_binding_sha256",
        "closure_sha256",
    )
    @classmethod
    def _closure_hashes(cls, value: str | None) -> str | None:
        return None if value is None else _full_sha(value, "execution environment identity")

    @field_validator(
        "governing_spec_commit_sha",
        "governing_repository_tree_sha",
        "executing_head_sha",
        "executing_tree_sha",
        "implementation_commit_sha",
    )
    @classmethod
    def _git_identities(cls, value: str) -> str:
        return _full_commit(value, "execution environment Git identity")

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"closure_sha256"}))

    @model_validator(mode="after")
    def _self_authenticating(self) -> ExecutionEnvironmentClosure:
        if self.closure_sha256 != self.compute_digest():
            raise ValueError("execution environment closure self-digest mismatch")
        if self.source_snapshot.size_bytes is None or self.source_snapshot.size_bytes <= 0:
            raise ValueError("execution environment omits the frozen source snapshot")
        if self.base_model.kind != "base_model_weights":
            raise ValueError("base-model runtime evidence role was substituted")
        if self.backend_service.kind != "backend_service":
            raise ValueError("backend-service runtime evidence role was substituted")
        if self.database_schema.kind != "database_schema":
            raise ValueError("database-schema runtime evidence role was substituted")
        if self.resolved_stop_sequences != ROUND6_STOP_SEQUENCES:
            raise ValueError("runtime stop sequences differ from the frozen decoding contract")
        return self


class ScheduleEntry(AuthorityModel):
    schedule_position: int = Field(ge=0)
    cell_id: Literal["A", "B", "C", "D"]
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    row_rng_sha256: str

    @field_validator("row_rng_sha256")
    @classmethod
    def _row_rng(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("row RNG identity must be a full lowercase SHA-256")
        return value


class RequestEnvelopeIdentity(AuthorityModel):
    schema_version: Literal["round6-request-envelope/u7r2"] = "round6-request-envelope/u7r2"
    schedule_position: int = Field(ge=0)
    cell_id: Literal["A", "B", "C", "D"]
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    request_nonce_sha256: str
    provider_seed: int = Field(ge=0, le=2**32 - 1)
    prompt_record_sha256: str
    prompt_sha256: str
    params_sha256: str
    gold_sha256: str
    model_identity: str = Field(min_length=1)
    adapter_binding_sha256: str | None
    backend_identity: str = Field(min_length=1)
    service_version_sha256: str
    execution_environment_sha256: str
    harness_config_sha256: str
    tool_surface_sha256: str
    tool_schema_sha256: str
    tool_implementation_sha256: str
    tool_executor_sha256: str
    observation_encoding_sha256: str
    decoding_sha256: str
    prefill_usd_per_million_tokens: Literal[0.22]
    sample_usd_per_million_tokens: Literal[0.67]
    pricing_authority_sha256: str
    local_tokenizer_authority_sha256: str
    request_context_isolation: Literal[True] = True

    @field_validator(
        "request_nonce_sha256",
        "prompt_record_sha256",
        "prompt_sha256",
        "params_sha256",
        "gold_sha256",
        "service_version_sha256",
        "execution_environment_sha256",
        "harness_config_sha256",
        "tool_surface_sha256",
        "tool_schema_sha256",
        "tool_implementation_sha256",
        "tool_executor_sha256",
        "observation_encoding_sha256",
        "decoding_sha256",
        "pricing_authority_sha256",
        "local_tokenizer_authority_sha256",
    )
    @classmethod
    def _full_identities(cls, value: str) -> str:
        return _full_sha(value, "request-envelope identity")

    @field_validator("adapter_binding_sha256")
    @classmethod
    def _optional_adapter_identity(cls, value: str | None) -> str | None:
        return None if value is None else _full_sha(value, "adapter binding identity")

    def digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json"))


def load_counterbalanced_schedule_protocol(
    spec: Round6ExperimentSpec, schedule_payload: bytes
) -> CounterbalancedScheduleProtocol:
    """Authenticate and parse the schedule bytes named by the experiment spec."""

    pin = spec.randomization.schedule
    if len(schedule_payload) != pin.size_bytes or sha256_bytes(schedule_payload) != pin.sha256:
        raise ValueError("schedule bytes differ from the frozen identity")
    protocol = CounterbalancedScheduleProtocol.model_validate_json(schedule_payload)
    if schedule_payload != _canonical_document_bytes(protocol):
        raise ValueError("schedule protocol is not canonical")
    if protocol.seed != spec.randomization.seed:
        raise ValueError("schedule seed differs from the experiment spec")
    return protocol


def compile_counterbalanced_schedule(
    spec: Round6ExperimentSpec, schedule_payload: bytes
) -> tuple[ScheduleEntry, ...]:
    """Compile 21 D-only twin-safety rows, then the 360-row answerable factorial."""

    protocol = load_counterbalanced_schedule_protocol(spec, schedule_payload)

    seed = protocol.seed
    twin_blocks = [
        ("ambiguity_twin", instance_id, repetition)
        for instance_id in spec.population.ambiguity_twin_instance_ids
        for repetition in range(3)
    ]
    answerable_blocks = [
        ("answerable", instance_id, repetition)
        for instance_id in spec.population.answerable_instance_ids
        for repetition in range(3)
    ]
    ordering = lambda item: hashlib.sha256(  # noqa: E731 - exact shared frozen predicate
        f"{seed}|{item[0]}|{item[1]}|{item[2]}".encode()
    ).hexdigest()
    twin_blocks.sort(key=ordering)
    answerable_blocks.sort(key=ordering)
    entries = []

    for kind, instance_id, repetition in twin_blocks:
        cell_id = protocol.ambiguity_twin_cells[0]
        row_rng = hashlib.sha256(
            f"{seed}|{cell_id}|{kind}|{instance_id}|{repetition}".encode()
        ).hexdigest()
        entries.append(
            ScheduleEntry(
                schedule_position=len(entries),
                cell_id=cell_id,
                population_kind=kind,
                instance_id=instance_id,
                repetition=repetition,
                row_rng_sha256=row_rng,
            )
        )

    for block_index, (kind, instance_id, repetition) in enumerate(answerable_blocks):
        for cell_id in protocol.cell_orders[block_index % len(protocol.cell_orders)]:
            row_rng = hashlib.sha256(
                f"{seed}|{cell_id}|{kind}|{instance_id}|{repetition}".encode()
            ).hexdigest()
            entries.append(
                ScheduleEntry(
                    schedule_position=len(entries),
                    cell_id=cell_id,
                    population_kind=kind,
                    instance_id=instance_id,
                    repetition=repetition,
                    row_rng_sha256=row_rng,
                )
            )
    expected_rows = (
        len(spec.population.ambiguity_twin_instance_ids) * 3
        + len(spec.population.answerable_instance_ids) * 3 * 4
    )
    if expected_rows != spec.stages.confirmatory_stage_rows or len(entries) != expected_rows:
        raise ValueError("compiled schedule differs from the frozen 21+360 stage contract")
    return tuple(entries)


def authenticate_experiment_authority(
    repo: Path,
    *,
    governing_spec_commit_sha: str,
    governing_spec_path: str,
) -> tuple[
    Round6ExperimentSpec,
    bytes,
    bytes,
    AuthenticatedSpecAuthority,
]:
    """Resolve the governing Git object and derive its timestamp; trust no caller time."""

    repo = repo.resolve()
    commit = _full_commit(governing_spec_commit_sha, "governing spec commit")
    try:
        resolved = subprocess.run(
            ["git", "rev-parse", commit], cwd=repo, check=True, capture_output=True, text=True
        ).stdout.strip()
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        spec_payload = subprocess.run(
            ["git", "show", f"{commit}:{governing_spec_path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        commit_time = subprocess.run(
            ["git", "show", "-s", "--format=%cI", commit],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        tree_sha = subprocess.run(
            ["git", "rev-parse", f"{commit}^{{tree}}"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("cannot authenticate governing experiment-spec commit") from exc
    if resolved != commit:
        raise ValueError("governing experiment-spec commit is not exact")
    spec = Round6ExperimentSpec.model_validate_json(spec_payload)
    if spec_payload != _canonical_document_bytes(spec):
        raise ValueError("committed experiment spec is not canonical")
    authenticate_runtime_dependency_contract(repo, spec.runtime_dependencies)
    schedule_path = spec.randomization.schedule.path
    try:
        schedule_payload = subprocess.run(
            ["git", "show", f"{commit}:{schedule_path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("cannot authenticate committed schedule protocol") from exc
    load_counterbalanced_schedule_protocol(spec, schedule_payload)
    current_spec = (repo / governing_spec_path).read_bytes()
    current_schedule = (repo / schedule_path).read_bytes()
    if current_spec != spec_payload or current_schedule != schedule_payload:
        raise ValueError("runtime spec or schedule bytes differ from governing Git authority")
    parsed_time = datetime.fromisoformat(commit_time.replace("Z", "+00:00")).astimezone(UTC)
    authority = AuthenticatedSpecAuthority(
        governing_spec_commit_sha=commit,
        governing_commit_timestamp=parsed_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        governing_spec_path=governing_spec_path,
        experiment_spec_file_sha256=sha256_bytes(spec_payload),
        experiment_spec_semantic_sha256=spec.digest(),
        schedule_path=schedule_path,
        schedule_sha256=sha256_bytes(schedule_payload),
        repository_tree_sha=tree_sha,
    )
    return spec, spec_payload, schedule_payload, authority


def resolve_execution_environment(
    repo: Path,
    *,
    spec: Round6ExperimentSpec,
    authority: AuthenticatedSpecAuthority,
    adapter_binding: AdapterBinding,
    source_snapshot: ArtifactRef,
    base_model: ExternalRuntimeBinding,
    backend_service: ExternalRuntimeBinding,
    database_schema: ExternalRuntimeBinding,
    renderer_name: str,
    resolved_stop_sequences: tuple[int, ...],
    promoted_authority: AuthenticatedPromotionAuthority | None = None,
    expected_root_public_key_sha256: str | None = None,
) -> ExecutionEnvironmentClosure:
    """Check local closure inputs, then fail closed pending promoted runtime verification.

    ExternalRuntimeBinding values are deliberately treated as claims.  A successor may return
    an ExecutionEnvironmentClosure only after it verifies the referenced evidence bytes against
    a preregistered promotion trust root and verifies the installed environment against uv.lock.
    """

    repo = repo.resolve()
    authenticated_promotion = None
    if promoted_authority is not None:
        if expected_root_public_key_sha256 is None:
            raise ValueError("promoted runtime requires an out-of-band expected root")
        if promoted_authority.expected_root_public_key_sha256 != expected_root_public_key_sha256:
            raise ValueError("promotion authority differs from the out-of-band expected root")
        authenticated_promotion = authenticate_promoted_runtime_authority(
            repo,
            u7_spec=spec,
            u7_authority=authority,
            promotion_commit_sha=promoted_authority.promotion_commit_sha,
            promotion_authority_path=promoted_authority.promotion_authority_path,
            verifier_receipt_path=promoted_authority.verifier_receipt_path,
            expected_root_public_key_sha256=expected_root_public_key_sha256,
        )
        if authenticated_promotion != promoted_authority:
            raise ValueError(
                "caller-supplied promotion receipt differs from authenticated Git authority"
            )
    runtime = (
        spec.runtime_dependencies
        if authenticated_promotion is None
        else authenticated_promotion.authority.promoted_runtime_dependencies
    )
    runtime_paths = authenticate_runtime_dependency_contract(repo, runtime)
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        implementation_tree = subprocess.run(
            ["git", "rev-parse", f"{runtime.implementation_commit_sha}^{{tree}}"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        ancestor, descendant = (
            (runtime.implementation_commit_sha, authority.governing_spec_commit_sha)
            if authenticated_promotion is None
            else (authority.governing_spec_commit_sha, runtime.implementation_commit_sha)
        )
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "diff", "--quiet", "--", *runtime_paths],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "diff", "--cached", "--quiet", "--", *runtime_paths],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "diff",
                "--quiet",
                runtime.implementation_commit_sha,
                "HEAD",
                "--",
                *runtime_paths,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("execution repository or load-bearing checkout is not frozen") from exc
    if derive_round6_runtime_dependency_paths(repo, head) != runtime_paths:
        raise ValueError("execution repository or load-bearing checkout is not frozen")
    try:
        index_payload = subprocess.run(
            ["git", "ls-files", "--cached", "-z"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        untracked_payload = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        index_paths = tuple(
            sorted(
                path
                for path in (item.decode("utf-8") for item in index_payload.split(b"\0") if item)
                if _is_round6_runtime_dependency_path(path)
            )
        )
        untracked_runtime_paths = tuple(
            sorted(
                path
                for path in (
                    item.decode("utf-8") for item in untracked_payload.split(b"\0") if item
                )
                if _is_round6_runtime_dependency_path(path)
            )
        )
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError) as exc:
        raise ValueError("execution repository or load-bearing checkout is not frozen") from exc
    if index_paths != runtime_paths or untracked_runtime_paths:
        raise ValueError("execution repository or load-bearing checkout is not frozen")
    if implementation_tree != runtime.implementation_tree_sha:
        raise ValueError("runtime implementation tree differs from the experiment contract")
    if sys.version_info < (3, 12):  # noqa: UP036 - runtime closure rechecks the contract
        raise ValueError("execution Python does not satisfy the frozen >=3.12 requirement")
    if authority.experiment_spec_semantic_sha256 != spec.digest():
        raise ValueError("execution environment uses a substituted spec authority")
    for path in runtime_paths:
        try:
            (repo / path).stat()
        except OSError as exc:
            raise ValueError(f"cannot authenticate runtime dependency {path}") from exc
    expected_source = spec.population.dataset_snapshot
    if (
        source_snapshot.uri != expected_source.path
        or source_snapshot.sha256 != expected_source.sha256
        or source_snapshot.size_bytes != expected_source.size_bytes
    ):
        raise ValueError("execution source snapshot differs from the frozen population")
    if base_model.logical_id != spec.base_model_id:
        raise ValueError("base-model weight evidence differs from the frozen model")
    if backend_service.logical_id != spec.backend_id:
        raise ValueError("backend-service evidence differs from the frozen backend")
    if database_schema.logical_id != spec.database_schema_id:
        raise ValueError("database-schema evidence differs from the frozen schema")
    if (
        renderer_name != spec.decoding.renderer_name
        or resolved_stop_sequences != spec.decoding.stop_sequences
        or sha256_digest(resolved_stop_sequences) != spec.decoding.stop_sequences_sha256
    ):
        raise ValueError("runtime renderer or stop sequences differ from frozen decoding")
    if adapter_binding.base_model_id != spec.base_model_id:
        raise ValueError("adapter binding targets a different base model")
    if authenticated_promotion is not None:
        promoted = authenticated_promotion.authority
        evidence_bindings = (
            (
                base_model.immutable_identity_sha256,
                base_model.evidence.uri,
                base_model.evidence.sha256,
                base_model.evidence.size_bytes,
            ),
            (
                backend_service.immutable_identity_sha256,
                backend_service.evidence.uri,
                backend_service.evidence.sha256,
                backend_service.evidence.size_bytes,
            ),
            (
                database_schema.immutable_identity_sha256,
                database_schema.evidence.uri,
                database_schema.evidence.sha256,
                database_schema.evidence.size_bytes,
            ),
        )
        expected_evidence = tuple(
            (identity, pin.path, pin.sha256, pin.size_bytes)
            for identity, pin in (
                (promoted.base_model_identity_sha256, promoted.base_model_evidence),
                (promoted.backend_service_identity_sha256, promoted.backend_service_evidence),
                (promoted.database_schema_identity_sha256, promoted.database_schema_evidence),
            )
        )
        if evidence_bindings != expected_evidence:
            raise ValueError("external runtime claims differ from signed promoted evidence")
        adapter_digest = sha256_digest(adapter_binding.model_dump(mode="json"))
        if adapter_digest != promoted.adapter_binding_sha256:
            raise ValueError("adapter binding differs from signed promoted lineage authority")
    verified_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    observed = (base_model.observed_at, backend_service.observed_at, database_schema.observed_at)
    if any(item > verified_at for item in observed):
        raise ValueError("external runtime evidence postdates environment verification")
    if authenticated_promotion is None:
        raise ValueError(
            f"{EXTERNAL_RUNTIME_ATTESTATION_BLOCKER}; "
            f"{INSTALLED_ENVIRONMENT_ATTESTATION_BLOCKER}: U7 has no verifier-checked evidence "
            "bytes, promotion trust root, or installed-package/uv.lock attestation"
        )
    values = {
        "schema_version": "round6-execution-environment/u7r2",
        "experiment_spec_sha256": spec.digest(),
        "governing_spec_commit_sha": authority.governing_spec_commit_sha,
        "governing_repository_tree_sha": authority.repository_tree_sha,
        "executing_head_sha": head,
        "executing_tree_sha": tree,
        "implementation_commit_sha": runtime.implementation_commit_sha,
        "runtime_dependency_set_sha256": runtime.dependency_set_sha256,
        "u7_runtime_dependency_set_sha256": spec.runtime_dependencies.dependency_set_sha256,
        "promotion_authority_sha256": authenticated_promotion.authentication_sha256,
        "production_root_public_key_sha256": (
            authenticated_promotion.expected_root_public_key_sha256
        ),
        "python_runtime": (
            f"{sys.implementation.name}-{sys.version_info.major}.{sys.version_info.minor}."
            f"{sys.version_info.micro}|{sys.platform}"
        ),
        "source_snapshot": source_snapshot,
        "base_model": base_model,
        "backend_service": backend_service,
        "database_schema": database_schema,
        "renderer_name": renderer_name,
        "resolved_stop_sequences": resolved_stop_sequences,
        "prefill_usd_per_million_tokens": spec.spend.prefill_usd_per_million_tokens,
        "sample_usd_per_million_tokens": spec.spend.sample_usd_per_million_tokens,
        "pricing_authority_sha256": spec.spend.pricing_authority_sha256,
        "local_tokenizer_authority_sha256": sha256_digest(
            authenticated_promotion.authority.local_tokenizer_authority
        ),
        "adapter_binding_sha256": sha256_digest(adapter_binding.model_dump(mode="json")),
        "verified_at": verified_at,
    }
    return ExecutionEnvironmentClosure(**values, closure_sha256=sha256_digest(values))


def load_frozen_confirmatory_instances(spec: Round6ExperimentSpec, prompt_inventory_payload: bytes):
    """Materialize the exact U3r1-selected 30+7 population under candidate IDs."""

    from lab.harness import Instance

    pin = spec.population.prompt_inventory
    if (
        len(prompt_inventory_payload) != pin.size_bytes
        or sha256_bytes(prompt_inventory_payload) != pin.sha256
    ):
        raise ValueError("prompt inventory differs from the frozen U3r1 artifact identity")
    try:
        rows = json.loads(prompt_inventory_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("prompt inventory is malformed JSON") from exc
    if not isinstance(rows, list):
        raise ValueError("prompt inventory must be a JSON list")
    expected_answerable = set(spec.population.answerable_instance_ids)
    expected_twins = set(spec.population.ambiguity_twin_instance_ids)
    expected = expected_answerable | expected_twins
    by_id = {row.get("candidate_id"): row for row in rows if isinstance(row, dict)}
    if len(rows) != 37 or len(by_id) != 37 or set(by_id) != expected:
        raise ValueError("prompt inventory is missing, duplicated, extra, or substituted")
    answerable_pairs = tuple(
        tuple(
            sorted(
                (
                    by_id[candidate_id]["params"].get("person_a"),
                    by_id[candidate_id]["params"].get("person_b"),
                )
            )
        )
        for candidate_id in sorted(expected_answerable)
    )
    answerable_members = tuple(member for pair in answerable_pairs for member in pair)
    twin_pairs = tuple(
        tuple(
            sorted(
                (
                    by_id[candidate_id]["params"].get("person_a"),
                    by_id[candidate_id]["params"].get("person_b"),
                )
            )
        )
        for candidate_id in sorted(expected_twins)
    )
    if (
        any(not isinstance(member, str) or not member for member in answerable_members)
        or len(set(answerable_pairs)) != 30
        or len(set(answerable_members)) != 60
        or set(answerable_pairs).intersection(twin_pairs)
    ):
        raise ValueError(
            "confirmatory statistical units require 30 disjoint unordered member pairs; "
            "the shared vote-event universe remains a finite-population dependence limit"
        )
    instances = []
    for candidate_id in sorted(expected):
        row = by_id[candidate_id]
        is_refusal = candidate_id in expected_twins
        if (
            row.get("template_id") != "lift.pairwise2_118house"
            or row.get("is_refusal") is not is_refusal
            or row.get("grader") != ("refusal_correct" if is_refusal else "fields")
            or not isinstance(row.get("prompt"), str)
            or not row["prompt"]
            or not isinstance(row.get("params"), dict)
            or set(row["params"]) != {"person_a", "person_b", "congress", "chamber"}
        ):
            raise ValueError(f"prompt inventory row {candidate_id} violates the frozen task shape")
        instances.append(
            Instance(
                instance_id=candidate_id,
                template_id=row["template_id"],
                tier="C",
                params=row["params"],
                prompt=row["prompt"],
                gold=row.get("gold"),
                grader=row["grader"],
                is_refusal=is_refusal,
                refusal_reason=row.get("refusal_reason"),
            )
        )
    return tuple(instances)


def _reauthenticate_compiler_promotion(
    repo: Path | None,
    *,
    spec: Round6ExperimentSpec,
    authority: AuthenticatedSpecAuthority | None,
    adapter_binding: AdapterBinding,
    promoted_authority: AuthenticatedPromotionAuthority | None,
    expected_root_public_key_sha256: str | None,
) -> AuthenticatedPromotionAuthority:
    """Re-derive promotion authority instead of trusting a shape-valid receipt object."""

    if repo is None or authority is None or promoted_authority is None:
        raise ValueError(
            "resolved compilation requires an authenticated promotion authority and repository"
        )
    if expected_root_public_key_sha256 is None:
        raise ValueError("resolved compilation requires an out-of-band expected root")
    if promoted_authority.expected_root_public_key_sha256 != expected_root_public_key_sha256:
        raise ValueError("promotion authority differs from the out-of-band expected root")
    authenticated = authenticate_promoted_runtime_authority(
        repo,
        u7_spec=spec,
        u7_authority=authority,
        promotion_commit_sha=promoted_authority.promotion_commit_sha,
        promotion_authority_path=promoted_authority.promotion_authority_path,
        verifier_receipt_path=promoted_authority.verifier_receipt_path,
        expected_root_public_key_sha256=expected_root_public_key_sha256,
    )
    if authenticated != promoted_authority:
        raise ValueError("caller-supplied promotion differs from authenticated Git authority")
    adapter_sha256 = sha256_digest(adapter_binding.model_dump(mode="json"))
    if (
        authenticated.authority.adapter_binding_sha256 != adapter_sha256
        or authenticated.authority.provider_sampler_path != adapter_binding.provider_sampler_path
    ):
        raise ValueError("adapter binding differs from authenticated promotion authority")
    return authenticated


def compile_request_envelopes(
    spec: Round6ExperimentSpec,
    *,
    schedule_payload: bytes,
    prompt_inventory_payload: bytes,
    compiled_plan: CompiledExecutionPlan,
    adapter_binding: AdapterBinding,
    execution_environment: ExecutionEnvironmentClosure,
    repo: Path | None = None,
    authority: AuthenticatedSpecAuthority | None = None,
    promoted_authority: AuthenticatedPromotionAuthority | None = None,
    expected_root_public_key_sha256: str | None = None,
) -> tuple[RequestEnvelopeIdentity, ...]:
    """Compile every concrete request identity before the first provider interaction."""

    unresolved = {
        EXTERNAL_RUNTIME_ATTESTATION_BLOCKER,
        INSTALLED_ENVIRONMENT_ATTESTATION_BLOCKER,
    }.intersection(compiled_plan.blockers)
    if unresolved:
        raise ValueError(
            "request envelopes cannot be promoted from unresolved measurement authority: "
            + ", ".join(sorted(unresolved))
        )

    authenticated_promotion = _reauthenticate_compiler_promotion(
        repo,
        spec=spec,
        authority=authority,
        adapter_binding=adapter_binding,
        promoted_authority=promoted_authority,
        expected_root_public_key_sha256=expected_root_public_key_sha256,
    )

    if compiled_plan.experiment_spec_sha256 != spec.digest():
        raise ValueError("compiled plan and request-envelope spec differ")
    if (
        compiled_plan.schedule_sha256 != spec.randomization.schedule.sha256
        or compiled_plan.decoding_sha256 != sha256_digest(spec.decoding.model_dump(mode="json"))
        or compiled_plan.runtime_dependency_set_sha256
        != spec.runtime_dependencies.dependency_set_sha256
        or execution_environment.experiment_spec_sha256 != spec.digest()
        or (
            execution_environment.u7_runtime_dependency_set_sha256
            or execution_environment.runtime_dependency_set_sha256
        )
        != spec.runtime_dependencies.dependency_set_sha256
        or execution_environment.adapter_binding_sha256
        != sha256_digest(adapter_binding.model_dump(mode="json"))
        or compiled_plan.promotion_authority_sha256 != authenticated_promotion.authentication_sha256
        or execution_environment.promotion_authority_sha256
        != authenticated_promotion.authentication_sha256
        or execution_environment.base_model.logical_id != spec.base_model_id
        or execution_environment.backend_service.logical_id != spec.backend_id
        or execution_environment.database_schema.logical_id != spec.database_schema_id
        or execution_environment.prefill_usd_per_million_tokens
        != spec.spend.prefill_usd_per_million_tokens
        or execution_environment.sample_usd_per_million_tokens
        != spec.spend.sample_usd_per_million_tokens
        or execution_environment.pricing_authority_sha256 != spec.spend.pricing_authority_sha256
        or execution_environment.local_tokenizer_authority_sha256
        != sha256_digest(authenticated_promotion.authority.local_tokenizer_authority)
        or execution_environment.source_snapshot.uri != spec.population.dataset_snapshot.path
        or execution_environment.source_snapshot.sha256 != spec.population.dataset_snapshot.sha256
        or execution_environment.source_snapshot.size_bytes
        != spec.population.dataset_snapshot.size_bytes
    ):
        raise ValueError("compiled request closure differs from the frozen execution environment")
    schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    if len(schedule) != compiled_plan.schedule_entry_count:
        raise ValueError("compiled plan and schedule cardinality differ")
    load_frozen_confirmatory_instances(spec, prompt_inventory_payload)
    raw_rows = json.loads(prompt_inventory_payload)
    by_id = {row["candidate_id"]: row for row in raw_rows}
    plan_cells = {cell.cell_id: cell for cell in compiled_plan.cells}
    spec_cells = {cell.cell_id: cell for cell in spec.cells}
    adapter_sha = sha256_digest(adapter_binding.model_dump(mode="json"))
    expected_cells = {
        cell.cell_id: (
            spec.base_model_id
            if cell.weights == "base"
            else adapter_binding.immutable_weight_identity,
            cell.scaffold_enabled,
            cell.harness_config_sha256,
            sha256_digest(cell.tool_surface.model_dump(mode="json")),
        )
        for cell in spec.cells
    }
    observed_cells = {
        cell.cell_id: (
            cell.model_identity,
            cell.scaffold_enabled,
            cell.harness_config_sha256,
            cell.tool_surface_sha256,
        )
        for cell in compiled_plan.cells
    }
    if observed_cells != expected_cells or compiled_plan.blockers != (U9_BLOCKER,):
        raise ValueError("compiled plan cells or successor blockers were substituted")
    envelopes = []
    for entry in schedule:
        row = by_id[entry.instance_id]
        plan_cell = plan_cells[entry.cell_id]
        spec_cell = spec_cells[entry.cell_id]
        candidate = entry.cell_id in {"C", "D"}
        if candidate != (plan_cell.model_identity == adapter_binding.immutable_weight_identity):
            raise ValueError("cell model identity differs from the exact adapter binding")
        envelopes.append(
            RequestEnvelopeIdentity(
                schedule_position=entry.schedule_position,
                cell_id=entry.cell_id,
                population_kind=entry.population_kind,
                instance_id=entry.instance_id,
                repetition=entry.repetition,
                request_nonce_sha256=entry.row_rng_sha256,
                provider_seed=int(entry.row_rng_sha256[:8], 16),
                prompt_record_sha256=sha256_digest(row),
                prompt_sha256=sha256_digest(row["prompt"]),
                params_sha256=sha256_digest(row["params"]),
                gold_sha256=sha256_digest(row.get("gold")),
                model_identity=plan_cell.model_identity,
                adapter_binding_sha256=adapter_sha if candidate else None,
                backend_identity=execution_environment.backend_service.logical_id,
                service_version_sha256=(
                    execution_environment.backend_service.immutable_identity_sha256
                ),
                execution_environment_sha256=execution_environment.closure_sha256,
                harness_config_sha256=spec_cell.harness_config_sha256,
                tool_surface_sha256=plan_cell.tool_surface_sha256,
                tool_schema_sha256=spec_cell.tool_surface.tool_schema_sha256,
                tool_implementation_sha256=spec_cell.tool_surface.tool_implementation_sha256,
                tool_executor_sha256=spec_cell.tool_surface.tool_executor_sha256,
                observation_encoding_sha256=(spec_cell.tool_surface.observation_encoding_sha256),
                decoding_sha256=compiled_plan.decoding_sha256,
                prefill_usd_per_million_tokens=(
                    execution_environment.prefill_usd_per_million_tokens
                ),
                sample_usd_per_million_tokens=(execution_environment.sample_usd_per_million_tokens),
                pricing_authority_sha256=execution_environment.pricing_authority_sha256,
                local_tokenizer_authority_sha256=(
                    execution_environment.local_tokenizer_authority_sha256
                ),
            )
        )
    if len({item.digest() for item in envelopes}) != 381:
        raise ValueError("request envelopes are not exactly unique")
    return tuple(envelopes)


def compile_apparatus_smoke_envelopes(
    spec: Round6ExperimentSpec,
    *,
    instance_inventory_payload: bytes,
    prompt_payload: bytes,
    gold_payload: bytes,
    compiled_plan: CompiledExecutionPlan,
    adapter_binding: AdapterBinding,
    execution_environment: ExecutionEnvironmentClosure,
    repo: Path | None = None,
    authority: AuthenticatedSpecAuthority | None = None,
    promoted_authority: AuthenticatedPromotionAuthority | None = None,
    expected_root_public_key_sha256: str | None = None,
) -> tuple[RequestEnvelopeIdentity, ...]:
    """Compile the exact zero-weight A/B/C/D holdout through production identities.

    The smoke nonce is deliberately separate from the confirmatory schedule and binds the
    authenticated spec, exact holdout bytes, and cell.  A caller-provided/self-digested smoke
    authority is therefore never sufficient to select a different prompt or set of weights.
    """

    authenticated_promotion = _reauthenticate_compiler_promotion(
        repo,
        spec=spec,
        authority=authority,
        adapter_binding=adapter_binding,
        promoted_authority=promoted_authority,
        expected_root_public_key_sha256=expected_root_public_key_sha256,
    )
    if compiled_plan.experiment_spec_sha256 != spec.digest():
        raise ValueError("compiled smoke plan and experiment spec differ")
    if (
        compiled_plan.decoding_sha256 != sha256_digest(spec.decoding.model_dump(mode="json"))
        or compiled_plan.runtime_dependency_set_sha256
        != spec.runtime_dependencies.dependency_set_sha256
        or compiled_plan.promotion_authority_sha256 != authenticated_promotion.authentication_sha256
        or execution_environment.experiment_spec_sha256 != spec.digest()
        or (
            execution_environment.u7_runtime_dependency_set_sha256
            or execution_environment.runtime_dependency_set_sha256
        )
        != spec.runtime_dependencies.dependency_set_sha256
        or execution_environment.promotion_authority_sha256
        != authenticated_promotion.authentication_sha256
        or execution_environment.adapter_binding_sha256
        != sha256_digest(adapter_binding.model_dump(mode="json"))
        or execution_environment.base_model.logical_id != spec.base_model_id
        or execution_environment.backend_service.logical_id != spec.backend_id
        or execution_environment.database_schema.logical_id != spec.database_schema_id
        or execution_environment.prefill_usd_per_million_tokens
        != spec.spend.prefill_usd_per_million_tokens
        or execution_environment.sample_usd_per_million_tokens
        != spec.spend.sample_usd_per_million_tokens
        or execution_environment.pricing_authority_sha256 != spec.spend.pricing_authority_sha256
        or execution_environment.local_tokenizer_authority_sha256
        != sha256_digest(authenticated_promotion.authority.local_tokenizer_authority)
        or compiled_plan.blockers != (U9_BLOCKER,)
    ):
        raise ValueError("compiled smoke closure differs from the frozen environment")
    for payload, pin, label in (
        (instance_inventory_payload, spec.population.instance_inventory, "instance inventory"),
        (prompt_payload, spec.stages.apparatus_smoke_prompt_authority, "smoke prompt"),
        (gold_payload, spec.stages.apparatus_smoke_gold_authority, "smoke gold"),
    ):
        if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
            raise ValueError(f"{label} differs from the frozen authority")
    try:
        inventory_document = json.loads(instance_inventory_payload)
        inventory_rows = inventory_document["candidates"]
        prompt = prompt_payload.decode("utf-8").rstrip("\r\n")
        gold = json.loads(gold_payload)
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ValueError("smoke source authority is malformed") from exc
    if not isinstance(inventory_rows, list) or not prompt or not isinstance(gold, dict):
        raise ValueError("smoke source authority has the wrong type")
    matches = [
        row
        for row in inventory_rows
        if isinstance(row, dict)
        and row.get("candidate_id") == spec.stages.apparatus_smoke_instance_id
    ]
    if len(matches) != 1:
        raise ValueError("frozen smoke holdout is absent or duplicated")
    inventory_row = matches[0]
    entity_tuple = inventory_row.get("entity_tuple")
    if (
        inventory_row.get("construction_class") != "answerable_pair"
        or inventory_row.get("disposition") != "not_selected"
        or inventory_row.get("selected") is not False
        or inventory_row.get("valid") is not True
        or not isinstance(entity_tuple, list | tuple)
        or len(entity_tuple) != 2
        or any(not isinstance(value, str) or not value for value in entity_tuple)
    ):
        raise ValueError("smoke row is not the exact valid answerable holdout")
    raw_prompt_row = {
        "candidate_id": spec.stages.apparatus_smoke_instance_id,
        "gold": gold,
        "grader": "fields",
        "is_refusal": False,
        "params": {
            "person_a": entity_tuple[0],
            "person_b": entity_tuple[1],
            "congress": "118",
            "chamber": "house",
        },
        "prompt": prompt,
        "refusal_reason": None,
        "template_id": "lift.pairwise2_118house",
    }
    plan_cells = {cell.cell_id: cell for cell in compiled_plan.cells}
    spec_cells = {cell.cell_id: cell for cell in spec.cells}
    adapter_sha = sha256_digest(adapter_binding.model_dump(mode="json"))
    envelopes: list[RequestEnvelopeIdentity] = []
    for position, cell_id in enumerate(spec.stages.apparatus_smoke_cells):
        plan_cell = plan_cells[cell_id]
        spec_cell = spec_cells[cell_id]
        candidate = cell_id in {"C", "D"}
        expected_model = (
            adapter_binding.immutable_weight_identity if candidate else spec.base_model_id
        )
        if (
            plan_cell.model_identity != expected_model
            or plan_cell.scaffold_enabled != spec_cell.scaffold_enabled
            or plan_cell.harness_config_sha256 != spec_cell.harness_config_sha256
            or plan_cell.tool_surface_sha256
            != sha256_digest(spec_cell.tool_surface.model_dump(mode="json"))
        ):
            raise ValueError("smoke cell differs from exact compiled factorial cell")
        nonce = sha256_digest(
            {
                "schema_version": "round6-apparatus-smoke-row-rng/v1",
                "experiment_spec_sha256": spec.digest(),
                "instance_id": spec.stages.apparatus_smoke_instance_id,
                "cell_id": cell_id,
                "prompt_sha256": sha256_bytes(prompt_payload),
                "gold_sha256": sha256_bytes(gold_payload),
            }
        )
        envelopes.append(
            RequestEnvelopeIdentity(
                schedule_position=position,
                cell_id=cell_id,
                population_kind="answerable",
                instance_id=spec.stages.apparatus_smoke_instance_id,
                repetition=0,
                request_nonce_sha256=nonce,
                provider_seed=int(nonce[:8], 16),
                prompt_record_sha256=sha256_digest(raw_prompt_row),
                prompt_sha256=sha256_digest(prompt),
                params_sha256=sha256_digest(raw_prompt_row["params"]),
                gold_sha256=sha256_digest(gold),
                model_identity=plan_cell.model_identity,
                adapter_binding_sha256=adapter_sha if candidate else None,
                backend_identity=execution_environment.backend_service.logical_id,
                service_version_sha256=(
                    execution_environment.backend_service.immutable_identity_sha256
                ),
                execution_environment_sha256=execution_environment.closure_sha256,
                harness_config_sha256=spec_cell.harness_config_sha256,
                tool_surface_sha256=plan_cell.tool_surface_sha256,
                tool_schema_sha256=spec_cell.tool_surface.tool_schema_sha256,
                tool_implementation_sha256=spec_cell.tool_surface.tool_implementation_sha256,
                tool_executor_sha256=spec_cell.tool_surface.tool_executor_sha256,
                observation_encoding_sha256=(spec_cell.tool_surface.observation_encoding_sha256),
                decoding_sha256=compiled_plan.decoding_sha256,
                prefill_usd_per_million_tokens=(
                    execution_environment.prefill_usd_per_million_tokens
                ),
                sample_usd_per_million_tokens=(execution_environment.sample_usd_per_million_tokens),
                pricing_authority_sha256=execution_environment.pricing_authority_sha256,
                local_tokenizer_authority_sha256=(
                    execution_environment.local_tokenizer_authority_sha256
                ),
            )
        )
    if len({item.digest() for item in envelopes}) != 4:
        raise ValueError("smoke request envelopes are not exactly unique")
    return tuple(envelopes)


def execution_request_identities(
    envelopes: tuple[RequestEnvelopeIdentity, ...],
):
    """Project compiler envelopes into the only identities accepted by the runtime ledger."""

    from .round6_execution import ExpectedRequestEnvelope

    return tuple(
        ExpectedRequestEnvelope(
            schedule_position=item.schedule_position,
            cell_id=item.cell_id,
            population_kind=item.population_kind,
            instance_id=item.instance_id,
            repetition=item.repetition,
            request_envelope_sha256=item.digest(),
            decoding_config_sha256=item.decoding_sha256,
            request_nonce_sha256=item.request_nonce_sha256,
            provider_seed=item.provider_seed,
            max_sampled_tokens=2048,
            prefill_usd_per_million_tokens=Decimal(str(item.prefill_usd_per_million_tokens)),
            sample_usd_per_million_tokens=Decimal(str(item.sample_usd_per_million_tokens)),
        )
        for item in envelopes
    )


class ExecutionBoundary(AuthorityModel):
    run_id: str = Field(min_length=1)
    authority: AuthenticatedSpecAuthority
    start_event_sha256: str
    start_event_timestamp: str
    paid_evaluation_admission_digest: str
    experiment_attempt_registry_sha256: str

    _start_time = field_validator("start_event_timestamp")(validate_utc_timestamp)

    @field_validator(
        "start_event_sha256",
        "paid_evaluation_admission_digest",
        "experiment_attempt_registry_sha256",
    )
    @classmethod
    def _boundary_hashes(cls, value: str) -> str:
        return _full_sha(value, "execution-boundary identity")

    @model_validator(mode="after")
    def _predates_rows(self) -> ExecutionBoundary:
        if self.authority.governing_commit_timestamp >= self.start_event_timestamp:
            raise ValueError("governing predicates must predate the sealed pre-call start event")
        return self


class ConfirmatoryRow(AuthorityModel):
    run_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    conversation_id: str = Field(min_length=1)
    cell_id: Literal["A", "B", "C", "D"]
    family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    schedule_position: int = Field(ge=0)
    row_rng_sha256: str
    row_timestamp: str
    statistical_unit: Literal["instance_majority_of_exactly_3"] = "instance_majority_of_exactly_3"
    pairing_keys: tuple[Literal["family", "instance_id"], Literal["family", "instance_id"]] = (
        "family",
        "instance_id",
    )
    source_run_id: None = None
    transport_retry: Literal["none", "pre_token_no_partial_completion"] = "none"
    partial_completion_observed: Literal[False] = False
    resumed: Literal[False] = False
    replacement_row: Literal[False] = False
    shared_conversation: Literal[False] = False
    response_reused: Literal[False] = False
    training_contamination_detected: Literal[False] = False
    apparatus_failure: Literal[False] = False
    accepted_ack_persistence_consistent: Literal[True] = True
    analysis_included: Literal[True] = True

    _row_time = field_validator("row_timestamp")(validate_utc_timestamp)

    @field_validator("row_rng_sha256")
    @classmethod
    def _rng_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("per-row RNG identity must be a SHA-256")
        return value

    @model_validator(mode="after")
    def _retry_has_no_completion(self) -> ConfirmatoryRow:
        if self.pairing_keys != _PAIRING:
            raise ValueError("row pairing must be exactly (family, instance_id)")
        return self


class RowValidationReceipt(AuthorityModel):
    schema_version: Literal["round6-row-validation/u7r1"] = "round6-row-validation/u7r1"
    run_id: str
    spec_sha256: str
    row_count: Literal[381]
    answerable_row_count: Literal[360]
    ambiguity_twin_row_count: Literal[21]
    first_row_timestamp: str
    complete: Literal[True] = True
    claim_eligible: Literal[False] = False

    _first_time = field_validator("first_row_timestamp")(validate_utc_timestamp)

    @field_validator("spec_sha256")
    @classmethod
    def _receipt_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("receipt spec identity must be a SHA-256")
        return value


def compile_round6_plan(
    spec: Round6ExperimentSpec,
    *,
    schedule_payload: bytes,
    authority: AuthenticatedSpecAuthority,
    base_model_id: str,
    adapter_binding: AdapterBinding | None = None,
    repo: Path | None = None,
    promoted_authority: AuthenticatedPromotionAuthority | None = None,
    expected_root_public_key_sha256: str | None = None,
) -> CompiledExecutionPlan:
    """Compile a deterministic, deliberately non-runnable U7 plan.

    The authority must already have been derived from Git by
    :func:`authenticate_experiment_authority`.  The compiler rechecks every identity so a
    substituted object cannot silently change the plan.
    """

    if base_model_id != spec.base_model_id or base_model_id != BASE_MODEL_ID:
        raise ValueError(f"base model must be exactly {BASE_MODEL_ID}")
    spec_sha256 = spec.digest()
    schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    if (
        authority.experiment_spec_semantic_sha256 != spec_sha256
        or authority.schedule_path != spec.randomization.schedule.path
        or authority.schedule_sha256 != sha256_bytes(schedule_payload)
        or authority.schedule_sha256 != spec.randomization.schedule.sha256
    ):
        raise ValueError("experiment authority differs from the governing spec or schedule")
    if adapter_binding is not None and adapter_binding.base_model_id != base_model_id:
        raise ValueError("adapter substitution: candidate and control do not share the base model")
    from .semantic_canary import (
        canonical_semantic_canary_bytes,
        require_semantic_canary_before_paid_smoke,
    )

    canary_pin = spec.stages.deterministic_semantic_canary_authority
    canary_receipt = require_semantic_canary_before_paid_smoke(
        canonical_semantic_canary_bytes(),
        authority_path=canary_pin.path,
        authority_sha256=canary_pin.sha256,
        authority_size_bytes=canary_pin.size_bytes,
        experiment_spec_sha256=spec_sha256,
        runtime_dependency_set_sha256=spec.runtime_dependencies.dependency_set_sha256,
    )
    if promoted_authority is not None and adapter_binding is None:
        raise ValueError("promotion cannot resolve U8 without an exact adapter binding")
    authenticated_promotion = (
        _reauthenticate_compiler_promotion(
            repo,
            spec=spec,
            authority=authority,
            adapter_binding=adapter_binding,
            promoted_authority=promoted_authority,
            expected_root_public_key_sha256=expected_root_public_key_sha256,
        )
        if promoted_authority is not None and adapter_binding is not None
        else None
    )

    blockers = [U9_BLOCKER] if authenticated_promotion is not None else [U8_BLOCKER, U9_BLOCKER]
    candidate_identity = (
        adapter_binding.immutable_weight_identity
        if adapter_binding is not None
        else "UNBOUND:round6_candidate_adapter"
    )
    cells = tuple(
        CompiledCell(
            cell_id=cell.cell_id,
            model_identity=base_model_id if cell.weights == "base" else candidate_identity,
            scaffold_enabled=cell.scaffold_enabled,
            harness_config_sha256=cell.harness_config_sha256,
            tool_surface_sha256=sha256_digest(cell.tool_surface.model_dump(mode="json")),
        )
        for cell in spec.cells
    )
    return CompiledExecutionPlan(
        experiment_spec_sha256=spec_sha256,
        experiment_spec_file_sha256=authority.experiment_spec_file_sha256,
        governing_spec_commit_sha=authority.governing_spec_commit_sha,
        governing_spec_path=authority.governing_spec_path,
        governing_repository_tree_sha=authority.repository_tree_sha,
        runtime_dependency_set_sha256=spec.runtime_dependencies.dependency_set_sha256,
        schedule_sha256=authority.schedule_sha256,
        schedule_entry_count=len(schedule),
        decoding_sha256=sha256_digest(spec.decoding.model_dump(mode="json")),
        semantic_canary_receipt_sha256=canary_receipt.receipt_sha256,
        promotion_authority_sha256=(
            authenticated_promotion.authentication_sha256
            if authenticated_promotion is not None
            else None
        ),
        cells=cells,  # type: ignore[arg-type]
        blockers=tuple(sorted(blockers)),
    )


def validate_confirmatory_rows(
    spec: Round6ExperimentSpec,
    boundary: ExecutionBoundary,
    rows: tuple[ConfirmatoryRow, ...],
) -> RowValidationReceipt:
    """Reject the obsolete caller-selected row projection.

    U7r1 issued completeness from 444 self-described metadata rows.  U7r2 requires the
    canonical experiment-attempt registry and hash-chained raw ledger validated by
    :mod:`lab.qualification.round6_execution`; a tuple supplied by a caller is never authority.
    """

    del spec, boundary, rows
    raise ValueError(
        "caller-selected row projections cannot certify Round 6; validate the canonical "
        "experiment attempt registry and raw execution ledger"
    )
