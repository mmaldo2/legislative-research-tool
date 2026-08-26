from pathlib import Path

from lab.qualification.u8b_gate2_analysis import build_gate2_analysis

REPO = Path(__file__).resolve().parents[2]


def test_analysis_regrades_every_effective_row_and_separates_metrics() -> None:
    report = build_gate2_analysis(REPO, verify_source_scope=False)

    assert report["provenance"]["effective_rows"] == 162
    assert report["provenance"]["raw_rows_regraded"] == 162
    assert report["provenance"]["raw_hash_mismatches"] == 0
    assert report["provenance"]["persisted_regrade_mismatches"] == 0

    totals = report["results"]["total"]
    assert totals["answer_verdict_passed"] == 160
    assert totals["evidence_gate_passed"] == 49
    assert totals["corpus_admissible"] == 49
    assert totals["legacy_position_correct"] == 49
    assert report["metric_warning"]["legacy_correct_means"] == "corpus_admissible"

    by_stratum = {row["stratum"]: row for row in report["results"]["by_route_stratum"]}
    assert by_stratum["covoting_crossbody_empty"]["answer_verdict_passed"] == 74
    assert by_stratum["covoting_crossbody_empty"]["corpus_admissible"] == 0
    assert by_stratum["pairwise2_answerable"]["answer_verdict_passed"] == 37
    assert by_stratum["pairwise2_answerable"]["corpus_admissible"] == 0

    assert report["comparison"]["route_comparison_eligible"] is False
    assert report["comparison"]["reason"] == "routes_have_disjoint_task_strata"


def test_analysis_exposes_structural_gate_mismatches_and_gate_verdicts() -> None:
    report = build_gate2_analysis(REPO, verify_source_scope=True)

    audit = report["structural_gate_audit"]
    assert audit["crossbody"]["rows"] == 74
    assert audit["crossbody"]["complete_source_scope_impossible"] == 74
    assert audit["crossbody"]["answer_verdict_passed"] == 74
    assert audit["crossbody"]["corpus_admissible"] == 0
    assert audit["pairwise"]["answer_verdict_passed"] == 37
    assert audit["pairwise"]["wrong_query"] == 37
    assert audit["pairwise"]["exact_name_only_counterfactual_passed"] == 37

    reserve = report["reserve_audit"]
    assert reserve["rows"] == 136
    assert reserve["crossbody"]["complete_source_scope_impossible"] == 17
    assert reserve["current_corpus_shortfall"] == 113
    assert reserve["theoretical_maximum_admissions_under_current_gate"] == 119
    assert reserve["maximum_failures_tolerated"] == 6

    gates = {row["gate"]: row for row in report["certification_gates"]}
    assert gates["effective_fixed_schedule"]["status"] == "PASS"
    assert gates["raw_regrade_reproducibility"]["status"] == "PASS"
    assert gates["frozen_recovery_evaluator_identity"]["status"] == "FAIL"
    assert gates["primary_result_reporting"]["status"] == "QUALIFIED"
    assert gates["training_corpus_eligibility"]["status"] == "FAIL"
    assert gates["training_corpus_eligibility"]["shortfall_rows"] == 113
    assert gates["route_comparison"]["status"] == "NOT_ELIGIBLE"
    assert gates["u8_completion"]["status"] == "BLOCKED"
    assert report["next_step"]["decision"] == "prospective_gate_repair_before_reserve"
