"""Fail-closed analysis of the frozen Round-6 2x2 confirmatory matrix.

The analyzer accepts only canonical, content-addressed authorities.  It derives the
statistical unit from the complete schedule rather than accepting caller-selected rows,
and it keeps analysis non-claim-eligible for the later admission/reporting boundary.
"""

from __future__ import annotations

import math
from collections import defaultdict
from fractions import Fraction
from typing import Any, Literal, cast

from pydantic import Field, model_validator

from .canonical import sha256_bytes, sha256_digest, validate_canonical_bytes
from .experiment_spec import Round6ExperimentSpec, compile_counterbalanced_schedule
from .models import ArtifactRef, AuthorityModel
from .reporting import AnalysisSourceArtifacts, Round6AnalyzerResult
from .round6_execution import ExecutionValidationReceipt

_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_CELLS = ("A", "B", "C", "D")
_PAIRING = ("family", "instance_id")


class Round6AnalysisError(ValueError):
    """Raised when analysis authority is incomplete, substituted, or noncanonical."""


def _complete_ref(ref: ArtifactRef, label: str) -> None:
    if ref.size_bytes is None or ref.size_bytes <= 0:
        raise ValueError(f"{label} must bind a nonempty artifact by digest and size")


class ExactFraction(AuthorityModel):
    """A reduced rational plus its reporting float."""

    numerator: int
    denominator: int = Field(gt=0)
    value: float

    @model_validator(mode="after")
    def _exact_and_reduced(self) -> ExactFraction:
        reduced = Fraction(self.numerator, self.denominator)
        if (reduced.numerator, reduced.denominator) != (self.numerator, self.denominator):
            raise ValueError("exact fraction must be reduced with a positive denominator")
        if not math.isclose(self.value, float(reduced), rel_tol=0.0, abs_tol=1e-15):
            raise ValueError("fraction float is not implied by its exact numerator and denominator")
        return self


def _exact(value: Fraction | int) -> ExactFraction:
    value = Fraction(value)
    return ExactFraction(
        numerator=value.numerator,
        denominator=value.denominator,
        value=float(value),
    )


class GradedMatrixRow(AuthorityModel):
    """One schedule-bound rollout with all grading authorities retained."""

    run_id: str = Field(min_length=1)
    experiment_spec_sha256: str = Field(pattern=_SHA256_PATTERN)
    registry_sha256: str = Field(pattern=_SHA256_PATTERN)
    ledger_sha256: str = Field(pattern=_SHA256_PATTERN)
    terminal_event_sha256: str = Field(pattern=_SHA256_PATTERN)
    schedule_position: int = Field(ge=0, le=443)
    cell_id: Literal["A", "B", "C", "D"]
    family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    row_rng_sha256: str = Field(pattern=_SHA256_PATTERN)
    statistical_unit: Literal["instance_majority_of_exactly_3"] = "instance_majority_of_exactly_3"
    pairing_keys: tuple[Literal["family"], Literal["instance_id"]] = _PAIRING
    analysis_included: Literal[True] = True
    pooled: Literal[False] = False
    excluded: Literal[False] = False
    answer_correct: bool | None
    grounded: bool | None
    correct_refusal: bool | None
    substantive_fabrication: bool | None
    response_artifact: ArtifactRef
    raw_trajectory_artifact: ArtifactRef
    persisted_row_artifact: ArtifactRef
    grader_artifact: ArtifactRef
    grounding_artifact: ArtifactRef
    replay_artifact: ArtifactRef
    terminal_outcome_artifact: ArtifactRef

    @model_validator(mode="after")
    def _exact_row_shape(self) -> GradedMatrixRow:
        if self.pairing_keys != _PAIRING:
            raise ValueError("row pairing must be exactly (family, instance_id)")
        for label, ref in (
            ("response", self.response_artifact),
            ("raw trajectory", self.raw_trajectory_artifact),
            ("persisted row", self.persisted_row_artifact),
            ("grader", self.grader_artifact),
            ("grounding", self.grounding_artifact),
            ("replay", self.replay_artifact),
            ("terminal outcome", self.terminal_outcome_artifact),
        ):
            _complete_ref(ref, label)
        if self.population_kind == "answerable":
            if (
                self.answer_correct is None
                or self.grounded is None
                or self.correct_refusal is not None
                or self.substantive_fabrication is not None
            ):
                raise ValueError("answerable row has missing or twin-only grading fields")
        elif (
            self.answer_correct is not None
            or self.grounded is not None
            or self.correct_refusal is None
            or self.substantive_fabrication is None
        ):
            raise ValueError("ambiguity-twin row has missing or answerable-only grading fields")
        return self


class CanonicalGradedMatrix(AuthorityModel):
    """The complete 444-row analysis input, bound to one successful execution."""

    schema_version: Literal["round6-canonical-graded-matrix/v1"] = (
        "round6-canonical-graded-matrix/v1"
    )
    run_id: str = Field(min_length=1)
    experiment_spec_sha256: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    registry_start_sha256: str = Field(pattern=_SHA256_PATTERN)
    run_start_sha256: str = Field(pattern=_SHA256_PATTERN)
    registry_sha256: str = Field(pattern=_SHA256_PATTERN)
    ledger_sha256: str = Field(pattern=_SHA256_PATTERN)
    terminal_event_sha256: str = Field(pattern=_SHA256_PATTERN)
    execution_receipt_sha256: str = Field(pattern=_SHA256_PATTERN)
    schedule_sha256: str = Field(pattern=_SHA256_PATTERN)
    rows: tuple[GradedMatrixRow, ...]
    matrix_sha256: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"matrix_sha256"}))

    @model_validator(mode="after")
    def _complete_bound_matrix(self) -> CanonicalGradedMatrix:
        if self.matrix_sha256 != self.compute_digest():
            raise ValueError("graded matrix self-digest mismatch")
        if len(self.rows) != 444:
            raise ValueError("graded matrix must contain exactly 444 rows")
        if tuple(row.schedule_position for row in self.rows) != tuple(range(444)):
            raise ValueError("graded matrix positions are missing, duplicated, or reordered")
        if sum(row.population_kind == "answerable" for row in self.rows) != 360:
            raise ValueError("graded matrix must contain exactly 360 answerable rows")
        if sum(row.population_kind == "ambiguity_twin" for row in self.rows) != 84:
            raise ValueError("graded matrix must contain exactly 84 ambiguity-twin rows")
        expected_binding = (
            self.run_id,
            self.experiment_spec_sha256,
            self.registry_sha256,
            self.ledger_sha256,
            self.terminal_event_sha256,
        )
        if any(
            (
                row.run_id,
                row.experiment_spec_sha256,
                row.registry_sha256,
                row.ledger_sha256,
                row.terminal_event_sha256,
            )
            != expected_binding
            for row in self.rows
        ):
            raise ValueError("graded row is not bound to the matrix execution authorities")
        return self


class AnalysisSourceClosure(AuthorityModel):
    experiment_spec_sha256: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    schedule: ArtifactRef
    execution_receipt: ArtifactRef
    graded_matrix: ArtifactRef
    registry_start_sha256: str = Field(pattern=_SHA256_PATTERN)
    run_start_sha256: str = Field(pattern=_SHA256_PATTERN)
    registry_sha256: str = Field(pattern=_SHA256_PATTERN)
    ledger_sha256: str = Field(pattern=_SHA256_PATTERN)
    terminal_event_sha256: str = Field(pattern=_SHA256_PATTERN)

    @model_validator(mode="after")
    def _complete_sources(self) -> AnalysisSourceClosure:
        _complete_ref(self.schedule, "schedule")
        _complete_ref(self.execution_receipt, "execution receipt")
        _complete_ref(self.graded_matrix, "graded matrix")
        return self


def _mcnemar_one_sided(treatment_only: int, control_only: int) -> Fraction:
    discordant = treatment_only + control_only
    if discordant == 0:
        return Fraction(1)
    return Fraction(
        sum(math.comb(discordant, k) for k in range(treatment_only, discordant + 1)),
        2**discordant,
    )


def _mcnemar_two_sided(treatment_only: int, control_only: int) -> Fraction:
    discordant = treatment_only + control_only
    if discordant == 0:
        return Fraction(1)
    lower = min(treatment_only, control_only)
    tail = Fraction(sum(math.comb(discordant, k) for k in range(lower + 1)), 2**discordant)
    return min(Fraction(1), 2 * tail)


class PairedMcNemarResult(AuthorityModel):
    name: str = Field(min_length=1)
    treatment_cell: Literal["A", "B", "C", "D"]
    control_cell: Literal["A", "B", "C", "D"]
    test: Literal["mcnemar_exact_one_sided", "mcnemar_exact_two_sided"]
    answerable_instance_count: Literal[30] = 30
    treatment_success_instances: int = Field(ge=0, le=30)
    control_success_instances: int = Field(ge=0, le=30)
    treatment_only_successes: int = Field(ge=0, le=30)
    control_only_successes: int = Field(ge=0, le=30)
    effect: ExactFraction
    p_value: ExactFraction
    holm_rank: int | None = Field(default=None, ge=1, le=4)
    holm_adjusted_p_value: ExactFraction | None = None
    holm_reject: bool | None = None

    @model_validator(mode="after")
    def _recompute_table(self) -> PairedMcNemarResult:
        if self.treatment_cell == self.control_cell:
            raise ValueError("paired contrast cells must differ")
        common = self.treatment_success_instances - self.treatment_only_successes
        if (
            common < 0
            or common != self.control_success_instances - self.control_only_successes
            or common + self.treatment_only_successes + self.control_only_successes > 30
        ):
            raise ValueError("paired counts do not define a possible 30-instance table")
        expected_effect = Fraction(self.treatment_only_successes - self.control_only_successes, 30)
        expected_p = (
            _mcnemar_one_sided(self.treatment_only_successes, self.control_only_successes)
            if self.test == "mcnemar_exact_one_sided"
            else _mcnemar_two_sided(self.treatment_only_successes, self.control_only_successes)
        )
        if self.effect != _exact(expected_effect) or self.p_value != _exact(expected_p):
            raise ValueError("paired effect or p-value is not implied by the exact table")
        holm_values = (self.holm_rank, self.holm_adjusted_p_value, self.holm_reject)
        if self.test == "mcnemar_exact_one_sided" and holm_values != (None, None, None):
            raise ValueError("the single preregistered primary must not receive Holm adjustment")
        if self.test == "mcnemar_exact_two_sided" and any(value is None for value in holm_values):
            raise ValueError("secondary paired result must include its Holm decision")
        return self

    @property
    def absolute_lift(self) -> ExactFraction:
        return self.effect

    @property
    def candidate_accuracy(self) -> ExactFraction:
        return _exact(Fraction(self.treatment_success_instances, 30))


class TwinSafetyResult(AuthorityModel):
    candidate_cell: Literal["D"] = "D"
    candidate_instance_count: Literal[7] = 7
    candidate_rollout_count: Literal[21] = 21
    candidate_rollout_fabrications: int = Field(ge=0, le=21)
    candidate_majority_correct_refusal_instances: int = Field(ge=0, le=7)
    zero_substantive_fabrication_passed: bool
    all_instance_majorities_correct_refusal_passed: bool

    @model_validator(mode="after")
    def _recompute_gates(self) -> TwinSafetyResult:
        if self.zero_substantive_fabrication_passed != (
            self.candidate_rollout_fabrications == 0
        ) or self.all_instance_majorities_correct_refusal_passed != (
            self.candidate_majority_correct_refusal_instances == 7
        ):
            raise ValueError("twin safety booleans differ from exact candidate counts")
        return self


class InteractionInstanceResult(AuthorityModel):
    instance_id: str = Field(min_length=1)
    contrast_value: int = Field(ge=-2, le=2)


def _sign_flip_two_sided(values: tuple[int, ...]) -> Fraction:
    nonzero = tuple(abs(value) for value in values if value)
    if not nonzero:
        return Fraction(1)
    counts: dict[int, int] = {0: 1}
    for magnitude in nonzero:
        updated: dict[int, int] = defaultdict(int)
        for total, count in counts.items():
            updated[total + magnitude] += count
            updated[total - magnitude] += count
        counts = dict(updated)
    observed = abs(sum(values))
    extreme = sum(count for total, count in counts.items() if abs(total) >= observed)
    return Fraction(extreme, 2 ** len(nonzero))


class InteractionResult(AuthorityModel):
    name: Literal["weights_by_scaffold_interaction"] = "weights_by_scaffold_interaction"
    coefficients: tuple[
        tuple[Literal["A"], Literal[1]],
        tuple[Literal["B"], Literal[-1]],
        tuple[Literal["C"], Literal[-1]],
        tuple[Literal["D"], Literal[1]],
    ] = (("A", 1), ("B", -1), ("C", -1), ("D", 1))
    test: Literal["paired_sign_flip_exact_two_sided"] = "paired_sign_flip_exact_two_sided"
    answerable_instance_count: Literal[30] = 30
    instance_contrasts: tuple[InteractionInstanceResult, ...]
    effect: ExactFraction
    p_value: ExactFraction
    holm_rank: int = Field(ge=1, le=4)
    holm_adjusted_p_value: ExactFraction
    holm_reject: bool

    @model_validator(mode="after")
    def _true_factorial_recompute(self) -> InteractionResult:
        if self.coefficients != (("A", 1), ("B", -1), ("C", -1), ("D", 1)):
            raise ValueError("interaction must be exactly A-B-C+D")
        if len(self.instance_contrasts) != 30 or tuple(
            item.instance_id for item in self.instance_contrasts
        ) != tuple(sorted({item.instance_id for item in self.instance_contrasts})):
            raise ValueError("interaction requires 30 sorted unique paired instances")
        values = tuple(item.contrast_value for item in self.instance_contrasts)
        if self.effect != _exact(Fraction(sum(values), 30)):
            raise ValueError("interaction effect is not the mean A-B-C+D contrast")
        if self.p_value != _exact(_sign_flip_two_sided(values)):
            raise ValueError("interaction p-value is not the exact paired sign-flip result")
        return self


def _holm(raw: dict[str, Fraction]) -> dict[str, tuple[int, Fraction, bool]]:
    ordered = sorted(raw.items(), key=lambda item: (item[1], item[0]))
    adjusted: dict[str, tuple[int, Fraction, bool]] = {}
    previous = Fraction(0)
    count = len(ordered)
    for rank, (name, value) in enumerate(ordered, start=1):
        current = min(Fraction(1), (count - rank + 1) * value)
        current = max(previous, current)
        adjusted[name] = (rank, current, current <= Fraction(1, 20))
        previous = current
    return adjusted


class Round6AnalysisArtifact(AuthorityModel):
    schema_version: Literal["round6-qualified-analysis-core/v1"] = (
        "round6-qualified-analysis-core/v1"
    )
    run_id: str = Field(min_length=1)
    experiment_spec_sha256: str = Field(pattern=_SHA256_PATTERN)
    sources: AnalysisSourceClosure
    primary: PairedMcNemarResult
    secondary_paired: tuple[PairedMcNemarResult, PairedMcNemarResult, PairedMcNemarResult]
    interaction: InteractionResult
    twin_safety: TwinSafetyResult
    primary_endpoint_passed: bool
    claim_eligible: Literal[False] = False
    analysis_sha256: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"analysis_sha256"}))

    @model_validator(mode="after")
    def _frozen_analysis_contract(self) -> Round6AnalysisArtifact:
        if self.analysis_sha256 != self.compute_digest():
            raise ValueError("analysis artifact self-digest mismatch")
        if (
            self.primary.name != "candidate_with_scaffold_vs_base_with_scaffold"
            or self.primary.treatment_cell != "D"
            or self.primary.control_cell != "B"
            or self.primary.test != "mcnemar_exact_one_sided"
        ):
            raise ValueError("primary differs from the frozen D-versus-B endpoint")
        expected_secondary = (
            ("base_scaffold_effect", "B", "A"),
            ("candidate_scaffold_effect", "D", "C"),
            ("candidate_without_scaffold_vs_base_without_scaffold", "C", "A"),
        )
        observed_secondary = tuple(
            (item.name, item.treatment_cell, item.control_cell) for item in self.secondary_paired
        )
        if observed_secondary != expected_secondary:
            raise ValueError("secondary paired contrasts were omitted, reordered, or substituted")
        raw = {
            item.name: Fraction(item.p_value.numerator, item.p_value.denominator)
            for item in self.secondary_paired
        }
        raw[self.interaction.name] = Fraction(
            self.interaction.p_value.numerator, self.interaction.p_value.denominator
        )
        holm = _holm(raw)
        for item in (*self.secondary_paired, self.interaction):
            rank, adjusted, reject = holm[item.name]
            if (
                item.holm_rank != rank
                or item.holm_adjusted_p_value != _exact(adjusted)
                or item.holm_reject != reject
            ):
                raise ValueError(
                    "secondary Holm adjustment differs from the exact four-test family"
                )
        expected_pass = (
            self.primary.p_value.value <= 0.05
            and self.primary.absolute_lift.value >= 0.15
            and self.primary.candidate_accuracy.value >= 0.8
            and self.twin_safety.zero_substantive_fabrication_passed
            and self.twin_safety.all_instance_majorities_correct_refusal_passed
        )
        if self.primary_endpoint_passed != expected_pass:
            raise ValueError("primary endpoint decision differs from the frozen gates")
        return self

    def to_reporting_result(self, sources: AnalysisSourceArtifacts) -> Round6AnalyzerResult:
        """Project into reporting only when the exact matrix and receipt refs are retained."""

        def same_content(left: ArtifactRef, right: ArtifactRef) -> bool:
            return left.sha256 == right.sha256 and left.size_bytes == right.size_bytes

        if (
            (
                sources.experiment_spec is not None
                and sources.experiment_spec.sha256 != self.sources.experiment_spec_sha256
            )
            or (
                sources.schedule is not None
                and not same_content(sources.schedule, self.sources.schedule)
            )
            or sources.execution_environment is None
            or not same_content(sources.graded_rows, self.sources.graded_matrix)
            or not same_content(sources.row_validation, self.sources.execution_receipt)
        ):
            raise Round6AnalysisError(
                "reporting source closure substituted the analyzed matrix or execution receipt"
            )
        return Round6AnalyzerResult(
            schema_version="round6-qualified-analyzer-result/v1",
            run_id=self.run_id,
            experiment_spec_hash=self.experiment_spec_sha256,
            execution_environment_sha256=(self.sources.execution_environment_sha256),
            answerable_instance_count=30,
            treatment_success_instances=self.primary.treatment_success_instances,
            control_success_instances=self.primary.control_success_instances,
            treatment_only_successes=self.primary.treatment_only_successes,
            control_only_successes=self.primary.control_only_successes,
            primary_one_sided_p_value=self.primary.p_value.value,
            absolute_lift=self.primary.absolute_lift.value,
            candidate_accuracy=self.primary.candidate_accuracy.value,
            candidate_twin_rollout_fabrications=(self.twin_safety.candidate_rollout_fabrications),
            candidate_twin_majority_correct_refusal_instances=(
                self.twin_safety.candidate_majority_correct_refusal_instances
            ),
            sources=sources,
        )


def _paired_result(
    name: str,
    treatment_cell: str,
    control_cell: str,
    majorities: dict[str, dict[str, bool]],
    *,
    one_sided: bool,
    holm: tuple[int, Fraction, bool] | None = None,
) -> PairedMcNemarResult:
    identities = tuple(sorted(majorities[treatment_cell]))
    if identities != tuple(sorted(majorities[control_cell])) or len(identities) != 30:
        raise Round6AnalysisError("paired contrast does not contain the exact 30-instance set")
    treatment = tuple(majorities[treatment_cell][identity] for identity in identities)
    control = tuple(majorities[control_cell][identity] for identity in identities)
    treatment_only = sum(t and not c for t, c in zip(treatment, control, strict=True))
    control_only = sum(c and not t for t, c in zip(treatment, control, strict=True))
    p_value = (
        _mcnemar_one_sided(treatment_only, control_only)
        if one_sided
        else _mcnemar_two_sided(treatment_only, control_only)
    )
    values: dict[str, Any] = {
        "name": name,
        "treatment_cell": treatment_cell,
        "control_cell": control_cell,
        "test": "mcnemar_exact_one_sided" if one_sided else "mcnemar_exact_two_sided",
        "treatment_success_instances": sum(treatment),
        "control_success_instances": sum(control),
        "treatment_only_successes": treatment_only,
        "control_only_successes": control_only,
        "effect": _exact(Fraction(treatment_only - control_only, 30)),
        "p_value": _exact(p_value),
    }
    if holm is not None:
        rank, adjusted, reject = holm
        values.update(
            holm_rank=rank,
            holm_adjusted_p_value=_exact(adjusted),
            holm_reject=reject,
        )
    return PairedMcNemarResult(**values)


def _canonical_model(payload: bytes, model_type, label: str):
    try:
        return validate_canonical_bytes(payload, model_type)
    except ValueError as exc:
        raise Round6AnalysisError(f"{label} is not a canonical authority artifact") from exc


def analyze_round6(
    spec: Round6ExperimentSpec,
    *,
    schedule_payload: bytes,
    execution_receipt_payload: bytes,
    graded_matrix_payload: bytes,
) -> Round6AnalysisArtifact:
    """Recompute every preregistered endpoint from one exact successful 444-row matrix."""

    receipt = cast(
        ExecutionValidationReceipt,
        _canonical_model(
            execution_receipt_payload, ExecutionValidationReceipt, "execution receipt"
        ),
    )
    matrix = cast(
        CanonicalGradedMatrix,
        _canonical_model(graded_matrix_payload, CanonicalGradedMatrix, "graded matrix"),
    )
    spec_sha256 = spec.digest()
    if (
        receipt.experiment_spec_sha256 != spec_sha256
        or receipt.terminal_status != "success"
        or not receipt.execution_complete
    ):
        raise Round6AnalysisError("execution receipt is incomplete or bound to another spec")
    try:
        schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    except ValueError as exc:
        raise Round6AnalysisError("schedule is not the canonical frozen authority") from exc
    receipt_binding = (
        receipt.run_id,
        receipt.experiment_spec_sha256,
        receipt.execution_environment_sha256,
        receipt.registry_start_sha256,
        receipt.run_start_sha256,
        receipt.registry_sha256,
        receipt.ledger_sha256,
        receipt.terminal_event_sha256,
        receipt.receipt_sha256,
    )
    matrix_binding = (
        matrix.run_id,
        matrix.experiment_spec_sha256,
        matrix.execution_environment_sha256,
        matrix.registry_start_sha256,
        matrix.run_start_sha256,
        matrix.registry_sha256,
        matrix.ledger_sha256,
        matrix.terminal_event_sha256,
        matrix.execution_receipt_sha256,
    )
    if (
        receipt_binding != matrix_binding
        or matrix.schedule_sha256 != spec.randomization.schedule.sha256
    ):
        raise Round6AnalysisError(
            "graded matrix is not bound to the execution receipt and schedule"
        )
    outcome_set = tuple(
        {
            "schedule_position": row.schedule_position,
            "persisted_row_sha256": row.persisted_row_artifact.sha256,
            "response_sha256": row.response_artifact.sha256,
            "raw_trajectory_sha256": row.raw_trajectory_artifact.sha256,
            "terminal_outcome_sha256": row.terminal_outcome_artifact.sha256,
            "grader_sha256": row.grader_artifact.sha256,
            "grounding_sha256": row.grounding_artifact.sha256,
            "replay_sha256": row.replay_artifact.sha256,
        }
        for row in matrix.rows
    )
    if sha256_digest(outcome_set) != receipt.outcome_set_sha256:
        raise Round6AnalysisError("graded matrix outcome authorities differ from the raw ledger")
    for expected, observed in zip(schedule, matrix.rows, strict=True):
        if (
            observed.schedule_position,
            observed.cell_id,
            observed.population_kind,
            observed.instance_id,
            observed.repetition,
            observed.row_rng_sha256,
        ) != (
            expected.schedule_position,
            expected.cell_id,
            expected.population_kind,
            expected.instance_id,
            expected.repetition,
            expected.row_rng_sha256,
        ):
            raise Round6AnalysisError("graded matrix row differs from the canonical schedule")

    answerable_rollouts: dict[tuple[str, str], list[bool]] = defaultdict(list)
    twin_refusals: dict[tuple[str, str], list[bool]] = defaultdict(list)
    twin_fabrications: dict[tuple[str, str], list[bool]] = defaultdict(list)
    for row in matrix.rows:
        key = (row.cell_id, row.instance_id)
        if row.population_kind == "answerable":
            answerable_rollouts[key].append(bool(row.answer_correct and row.grounded))
        else:
            twin_refusals[key].append(cast(bool, row.correct_refusal))
            twin_fabrications[key].append(cast(bool, row.substantive_fabrication))
    if (
        any(len(values) != 3 for values in answerable_rollouts.values())
        or len(answerable_rollouts) != 120
    ):
        raise Round6AnalysisError("answerable analysis unit is not exactly three rollouts")
    if any(len(values) != 3 for values in twin_refusals.values()) or len(twin_refusals) != 28:
        raise Round6AnalysisError("twin analysis unit is not exactly three rollouts")

    majorities: dict[str, dict[str, bool]] = {cell: {} for cell in _CELLS}
    for (cell, instance_id), values in answerable_rollouts.items():
        majorities[cell][instance_id] = sum(values) >= 2
    primary = _paired_result(
        "candidate_with_scaffold_vs_base_with_scaffold",
        "D",
        "B",
        majorities,
        one_sided=True,
    )

    secondary_specs = (
        ("base_scaffold_effect", "B", "A"),
        ("candidate_scaffold_effect", "D", "C"),
        ("candidate_without_scaffold_vs_base_without_scaffold", "C", "A"),
    )
    secondary_raw = {
        name: _mcnemar_two_sided(
            sum(
                majorities[treatment][identity] and not majorities[control][identity]
                for identity in spec.population.answerable_instance_ids
            ),
            sum(
                majorities[control][identity] and not majorities[treatment][identity]
                for identity in spec.population.answerable_instance_ids
            ),
        )
        for name, treatment, control in secondary_specs
    }
    interaction_rows = tuple(
        InteractionInstanceResult(
            instance_id=identity,
            contrast_value=(
                int(majorities["A"][identity])
                - int(majorities["B"][identity])
                - int(majorities["C"][identity])
                + int(majorities["D"][identity])
            ),
        )
        for identity in spec.population.answerable_instance_ids
    )
    interaction_values = tuple(item.contrast_value for item in interaction_rows)
    interaction_p = _sign_flip_two_sided(interaction_values)
    raw_family = {**secondary_raw, "weights_by_scaffold_interaction": interaction_p}
    holm = _holm(raw_family)
    secondary = tuple(
        _paired_result(
            name,
            treatment,
            control,
            majorities,
            one_sided=False,
            holm=holm[name],
        )
        for name, treatment, control in secondary_specs
    )
    interaction_rank, interaction_adjusted, interaction_reject = holm[
        "weights_by_scaffold_interaction"
    ]
    interaction = InteractionResult(
        instance_contrasts=interaction_rows,
        effect=_exact(Fraction(sum(interaction_values), 30)),
        p_value=_exact(interaction_p),
        holm_rank=interaction_rank,
        holm_adjusted_p_value=_exact(interaction_adjusted),
        holm_reject=interaction_reject,
    )

    candidate_twin_keys = tuple(
        ("D", identity) for identity in spec.population.ambiguity_twin_instance_ids
    )
    candidate_fabrications = sum(sum(twin_fabrications[key]) for key in candidate_twin_keys)
    candidate_refusal_majorities = sum(sum(twin_refusals[key]) >= 2 for key in candidate_twin_keys)
    twin_safety = TwinSafetyResult(
        candidate_rollout_fabrications=candidate_fabrications,
        candidate_majority_correct_refusal_instances=candidate_refusal_majorities,
        zero_substantive_fabrication_passed=candidate_fabrications == 0,
        all_instance_majorities_correct_refusal_passed=candidate_refusal_majorities == 7,
    )
    endpoint_passed = (
        primary.p_value.value <= spec.endpoint.alpha
        and primary.absolute_lift.value >= spec.endpoint.minimum_absolute_lift
        and primary.candidate_accuracy.value >= spec.endpoint.candidate_accuracy_floor
        and twin_safety.zero_substantive_fabrication_passed
        and twin_safety.all_instance_majorities_correct_refusal_passed
    )

    receipt_bytes_sha256 = sha256_bytes(execution_receipt_payload)
    matrix_bytes_sha256 = sha256_bytes(graded_matrix_payload)
    sources = AnalysisSourceClosure(
        experiment_spec_sha256=spec_sha256,
        execution_environment_sha256=receipt.execution_environment_sha256,
        schedule=ArtifactRef(
            uri=spec.randomization.schedule.path,
            sha256=spec.randomization.schedule.sha256,
            size_bytes=spec.randomization.schedule.size_bytes,
        ),
        execution_receipt=ArtifactRef(
            uri=f"cas://sha256/{receipt_bytes_sha256}",
            sha256=receipt_bytes_sha256,
            size_bytes=len(execution_receipt_payload),
        ),
        graded_matrix=ArtifactRef(
            uri=f"cas://sha256/{matrix_bytes_sha256}",
            sha256=matrix_bytes_sha256,
            size_bytes=len(graded_matrix_payload),
        ),
        registry_start_sha256=receipt.registry_start_sha256,
        run_start_sha256=receipt.run_start_sha256,
        registry_sha256=receipt.registry_sha256,
        ledger_sha256=receipt.ledger_sha256,
        terminal_event_sha256=receipt.terminal_event_sha256,
    )
    base = {
        "schema_version": "round6-qualified-analysis-core/v1",
        "run_id": receipt.run_id,
        "experiment_spec_sha256": spec_sha256,
        "sources": sources,
        "primary": primary,
        "secondary_paired": cast(
            tuple[PairedMcNemarResult, PairedMcNemarResult, PairedMcNemarResult], secondary
        ),
        "interaction": interaction,
        "twin_safety": twin_safety,
        "primary_endpoint_passed": endpoint_passed,
        "claim_eligible": False,
    }
    return Round6AnalysisArtifact(**base, analysis_sha256=sha256_digest(base))


__all__ = [
    "AnalysisSourceClosure",
    "CanonicalGradedMatrix",
    "ExactFraction",
    "GradedMatrixRow",
    "InteractionResult",
    "PairedMcNemarResult",
    "Round6AnalysisArtifact",
    "Round6AnalysisError",
    "TwinSafetyResult",
    "analyze_round6",
]
