from __future__ import annotations

from dataclasses import replace

from lab.eval_v2.contracts import EvidenceState
from lab.eval_v2.feasibility import assess_feasibility
from lab.eval_v2.pairwise import load_pairwise_audit


def test_complete_witness_population_is_provider_eligible() -> None:
    report = assess_feasibility()

    assert report.status == "ELIGIBLE"
    assert report.population_size == 48
    assert report.answerable_count == 38
    assert report.refusal_count == 10
    assert report.task_quality_pass_count == 48
    assert report.answer_pass_count == 48
    assert report.evidence_pass_count == 48
    assert report.admission_count == 48
    assert report.attainable_admission_maximum == 48
    assert report.admission_slack == 0
    assert all(not row.reasons for row in report.rows)


def test_mathematically_unattainable_gate_is_ineligible() -> None:
    report = assess_feasibility(required_admissions=49)

    assert report.status == "INELIGIBLE"
    assert report.attainable_admission_maximum == 48
    assert report.admission_slack == -1


def test_one_broken_witness_blocks_provider_eligibility() -> None:
    audit = load_pairwise_audit()
    first = audit.rows[0]
    broken_evidence = (
        replace(
            first.canonical_evidence[0],
            state=EvidenceState.TRUNCATED,
            complete=False,
        ),
        *first.canonical_evidence[1:],
    )
    broken_row = replace(first, canonical_evidence=broken_evidence)
    broken_audit = replace(audit, rows=(broken_row, *audit.rows[1:]))

    report = assess_feasibility(broken_audit)

    assert report.status == "INELIGIBLE"
    assert report.answer_pass_count == 48
    assert report.evidence_pass_count == 47
    assert report.admission_count == 47
    assert report.rows[0].reasons == (
        "witness_evidence:fail",
        "witness_admission:reject",
    )


def test_report_is_human_readable_and_keeps_outcomes_separate() -> None:
    payload = assess_feasibility().to_dict()

    assert payload["status"] == "ELIGIBLE"
    assert payload["witness_outcomes"] == {
        "answer_pass": 48,
        "evidence_pass": 48,
        "corpus_admit": 48,
    }
    assert "correct" not in payload
    assert all("correct" not in row for row in payload["rows"])
