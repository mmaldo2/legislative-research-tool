"""Pre-spend semantic feasibility for the pairwise Inspect trial."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lab.eval_v2.contracts import (
    AdmissionVerdict,
    AnswerVerdict,
    QualificationVerdict,
)
from lab.eval_v2.pairwise import (
    PairwiseAudit,
    canonical_submission,
    evaluate_pairwise,
    load_pairwise_audit,
)


@dataclass(frozen=True, slots=True)
class FeasibilityRow:
    position: int
    candidate_id: str
    expected_behavior: str
    task_quality_pass: bool
    stored_gold_matches: bool
    answer_verdict: str
    evidence_qualification: str
    corpus_admission: str
    task_quality_checks: tuple[tuple[str, bool], ...]
    recomputed_gold: dict[str, int] | str
    witness: dict[str, Any]
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "position": self.position,
            "candidate_id": self.candidate_id,
            "expected_behavior": self.expected_behavior,
            "task_quality_pass": self.task_quality_pass,
            "stored_gold_matches": self.stored_gold_matches,
            "answer_verdict": self.answer_verdict,
            "evidence_qualification": self.evidence_qualification,
            "corpus_admission": self.corpus_admission,
            "task_quality_checks": dict(self.task_quality_checks),
            "recomputed_gold": self.recomputed_gold,
            "witness": self.witness,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class FeasibilityReport:
    status: str
    population_size: int
    answerable_count: int
    refusal_count: int
    task_quality_pass_count: int
    answer_pass_count: int
    evidence_pass_count: int
    admission_count: int
    attainable_admission_maximum: int
    required_admissions: int
    admission_slack: int
    rows: tuple[FeasibilityRow, ...]

    @property
    def eligible(self) -> bool:
        return self.status == "ELIGIBLE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "eval-v2-pairwise-feasibility/v1",
            "status": self.status,
            "population_size": self.population_size,
            "strata": {
                "answerable": self.answerable_count,
                "refusal": self.refusal_count,
            },
            "task_quality_pass_count": self.task_quality_pass_count,
            "witness_outcomes": {
                "answer_pass": self.answer_pass_count,
                "evidence_pass": self.evidence_pass_count,
                "corpus_admit": self.admission_count,
            },
            "declared_gate": {
                "attainable_admission_maximum": self.attainable_admission_maximum,
                "required_admissions": self.required_admissions,
                "slack": self.admission_slack,
            },
            "rows": [row.to_dict() for row in self.rows],
        }


def assess_feasibility(
    audit: PairwiseAudit | None = None,
    *,
    required_admissions: int | None = None,
) -> FeasibilityReport:
    """Run every canonical witness through the production composition root."""

    audit = audit or load_pairwise_audit()
    population = len(audit.rows)
    required = population if required_admissions is None else required_admissions
    if required < 0:
        raise ValueError("required admissions cannot be negative")

    report_rows: list[FeasibilityRow] = []
    answer_passes = evidence_passes = admissions = task_passes = 0
    for row in audit.rows:
        witness_submission = canonical_submission(row)
        evaluation = evaluate_pairwise(
            row.candidate,
            row.recomputed_gold,
            witness_submission,
            row.canonical_evidence,
        )
        task_pass = not row.reasons
        task_passes += int(task_pass)
        answer_passes += int(evaluation.answer_verdict is AnswerVerdict.PASS)
        evidence_passes += int(
            evaluation.evidence_qualification is QualificationVerdict.PASS
        )
        admissions += int(evaluation.corpus_admission is AdmissionVerdict.ADMIT)
        reasons = list(row.reasons)
        if evaluation.answer_verdict is not AnswerVerdict.PASS:
            reasons.append(f"witness_answer:{evaluation.answer_verdict.value}")
        if evaluation.evidence_qualification is not QualificationVerdict.PASS:
            reasons.append(
                f"witness_evidence:{evaluation.evidence_qualification.value}"
            )
        if evaluation.corpus_admission is not AdmissionVerdict.ADMIT:
            reasons.append(f"witness_admission:{evaluation.corpus_admission.value}")
        report_rows.append(
            FeasibilityRow(
                position=row.candidate.position,
                candidate_id=row.candidate.candidate_id,
                expected_behavior=(
                    "refusal" if row.candidate.is_refusal else "answerable"
                ),
                task_quality_pass=task_pass,
                stored_gold_matches=row.stored_gold_matches,
                answer_verdict=evaluation.answer_verdict.value,
                evidence_qualification=evaluation.evidence_qualification.value,
                corpus_admission=evaluation.corpus_admission.value,
                task_quality_checks=row.checks,
                recomputed_gold=(
                    {
                        "agreements": row.recomputed_gold.agreements,
                        "shared_events": row.recomputed_gold.shared_events,
                    }
                    if hasattr(row.recomputed_gold, "agreements")
                    else str(row.recomputed_gold)
                ),
                witness={
                    "submission": {
                        "refused": witness_submission.refused,
                        "agreements": witness_submission.agreements,
                        "shared_events": witness_submission.shared_events,
                    },
                    "tool_observations": [
                        {
                            "person_id": item.person_id,
                            "queried_as": item.queried_as,
                            "state": item.state.value,
                            "complete": item.complete,
                            "record_count": len(item.records),
                        }
                        for item in row.canonical_evidence
                    ],
                },
                reasons=tuple(reasons),
            )
        )

    attainable = sum(
        row.task_quality_pass
        and row.answer_verdict == AnswerVerdict.PASS.value
        and row.evidence_qualification == QualificationVerdict.PASS.value
        for row in report_rows
    )
    eligible = (
        task_passes == population
        and answer_passes == population
        and evidence_passes == population
        and admissions == population
        and attainable >= required
    )
    return FeasibilityReport(
        status="ELIGIBLE" if eligible else "INELIGIBLE",
        population_size=population,
        answerable_count=sum(not row.candidate.is_refusal for row in audit.rows),
        refusal_count=sum(row.candidate.is_refusal for row in audit.rows),
        task_quality_pass_count=task_passes,
        answer_pass_count=answer_passes,
        evidence_pass_count=evidence_passes,
        admission_count=admissions,
        attainable_admission_maximum=attainable,
        required_admissions=required,
        admission_slack=attainable - required,
        rows=tuple(report_rows),
    )


__all__ = ["FeasibilityReport", "FeasibilityRow", "assess_feasibility"]
