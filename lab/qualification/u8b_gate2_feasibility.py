"""Historical teacher-cost feasibility evidence for U8B Gate 2 authorities."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import sha256_bytes, sha256_digest
from .models import AuthorityModel

HISTORICAL_TEACHER_RUNS = (
    Path("lab/runs/teacher_r5teach0_covoting_118house.jsonl"),
    Path("lab/runs/teacher_r5teach3_pairwise2_118house.jsonl"),
)
EXPECTED_HISTORICAL_SHA256 = {
    HISTORICAL_TEACHER_RUNS[0]: "81970d0bfdf1d55a0f155f208b16bde19fe7bf88bfa072116f570fb689d0669b",
    HISTORICAL_TEACHER_RUNS[1]: "c3d12ee17ce75bbfce4ac161f180516815239ae9da08f333db2a2dd76a8e8f6e",
}


class TeacherCostSourceEvidence(AuthorityModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rows: int = Field(ge=1)
    successful_rows: int = Field(ge=1)
    successful_rows_over_cap: int = Field(ge=0)
    maximum_successful_cost_usd: str


class TeacherBudgetFeasibility(AuthorityModel):
    schema_version: Literal["u8b-gate2-teacher-budget-feasibility/v1"] = (
        "u8b-gate2-teacher-budget-feasibility/v1"
    )
    episode_cap_usd: str
    acceptance_requirement: Literal["every_teacher_episode_must_be_corpus_admissible"] = (
        "every_teacher_episode_must_be_corpus_admissible"
    )
    sources: tuple[TeacherCostSourceEvidence, ...]
    successful_rows: int = Field(ge=1)
    successful_rows_over_cap: int = Field(ge=0)
    feasible: bool
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> TeacherBudgetFeasibility:
        if self.successful_rows != sum(source.successful_rows for source in self.sources):
            raise ValueError("teacher feasibility success-row total differs")
        if self.successful_rows_over_cap != sum(
            source.successful_rows_over_cap for source in self.sources
        ):
            raise ValueError("teacher feasibility over-cap total differs")
        if self.feasible != (self.successful_rows_over_cap == 0):
            raise ValueError("teacher feasibility verdict differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("teacher feasibility digest differs")
        return self


def _cost(value: object, *, path: Path, line_number: int) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{path}:{line_number} has no numeric successful-row cost")
    try:
        cost = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{path}:{line_number} has an invalid cost") from exc
    if not cost.is_finite() or cost < 0:
        raise ValueError(f"{path}:{line_number} has an invalid cost")
    return cost


def _source_evidence(repo: Path, relative: Path, cap: Decimal) -> TeacherCostSourceEvidence:
    path = repo / relative
    payload = path.read_bytes()
    digest = sha256_bytes(payload)
    if digest != EXPECTED_HISTORICAL_SHA256[relative]:
        raise ValueError(f"{relative} differs from the pinned historical teacher evidence")
    rows = payload.splitlines()
    successful_costs: list[Decimal] = []
    for line_number, line in enumerate(rows, start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{relative}:{line_number} is not valid JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{relative}:{line_number} is not a JSON object")
        if row.get("result_subtype") == "success":
            successful_costs.append(_cost(row.get("cost"), path=relative, line_number=line_number))
    if not rows or not successful_costs:
        raise ValueError(f"{relative} lacks successful historical teacher rows")
    return TeacherCostSourceEvidence(
        path=relative.as_posix(),
        sha256=digest,
        rows=len(rows),
        successful_rows=len(successful_costs),
        successful_rows_over_cap=sum(cost > cap for cost in successful_costs),
        maximum_successful_cost_usd=format(max(successful_costs), "f"),
    )


def assess_teacher_budget_feasibility(
    repo: Path, episode_cap_usd: Decimal
) -> TeacherBudgetFeasibility:
    """Bind comparable successful teacher costs and test the all-rows cap requirement."""

    repo = repo.resolve()
    cap = Decimal(episode_cap_usd)
    if not cap.is_finite() or cap <= 0:
        raise ValueError("teacher episode cap must be positive and finite")
    sources = tuple(_source_evidence(repo, path, cap) for path in HISTORICAL_TEACHER_RUNS)
    values = {
        "episode_cap_usd": format(cap, "f"),
        "sources": sources,
        "successful_rows": sum(source.successful_rows for source in sources),
        "successful_rows_over_cap": sum(source.successful_rows_over_cap for source in sources),
        "feasible": all(source.successful_rows_over_cap == 0 for source in sources),
    }
    draft = TeacherBudgetFeasibility.model_construct(**values, record_sha256="0" * 64)
    body = draft.model_dump(mode="python", exclude={"record_sha256"})
    return TeacherBudgetFeasibility(**body, record_sha256=sha256_digest(body))


def require_teacher_budget_feasibility(
    repo: Path, episode_cap_usd: Decimal
) -> TeacherBudgetFeasibility:
    evidence = assess_teacher_budget_feasibility(repo, episode_cap_usd)
    if not evidence.feasible:
        raise RuntimeError(
            "teacher episode cap is contradicted by historical successful rows: "
            f"{evidence.successful_rows_over_cap}/{evidence.successful_rows} exceed "
            f"${evidence.episode_cap_usd}; refusing to write execution authority"
        )
    return evidence


__all__ = [
    "EXPECTED_HISTORICAL_SHA256",
    "HISTORICAL_TEACHER_RUNS",
    "TeacherBudgetFeasibility",
    "TeacherCostSourceEvidence",
    "assess_teacher_budget_feasibility",
    "require_teacher_budget_feasibility",
]
