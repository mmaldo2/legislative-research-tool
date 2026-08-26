"""Single-pass heldout audit and verdict contract for successor trials."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from lab.eval_v2.pairwise import (
    PairwiseAudit,
    PairwiseAuditRow,
    PairwiseGold,
    VoteRecord,
)
from lab.eval_v2.successor_stability import valid_positive_metric

_SCORE_COMPONENTS = ("answer_pass", "evidence_pass", "corpus_admit")


def validate_heldout_plumbing_contract(
    *,
    arms: Sequence[str],
    repetitions: int,
    sample_count: int,
    model_count: int,
    rule: dict[str, Any],
    bare_arm: str,
) -> None:
    """Require one frozen provider pass with exact quality and resource thresholds."""

    if tuple(arms) != (bare_arm,):
        raise ValueError("heldout_plumbing_contract_v1 requires the bare arm only")
    if repetitions != 1:
        raise ValueError("heldout_plumbing_contract_v1 requires exactly one repetition")
    if model_count != 1:
        raise ValueError("heldout_plumbing_contract_v1 requires exactly one model")
    for field in (
        "required_answer_passes_per_run",
        "required_evidence_passes_per_run",
        "required_corpus_admits_per_run",
    ):
        value = rule.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value != sample_count:
            raise ValueError(f"heldout_plumbing_contract_v1 {field} must equal the sample count")
    for field in ("max_input_tokens_per_run", "max_latency_ms_per_run"):
        if not valid_positive_metric(rule.get(field)):
            raise ValueError(f"heldout_plumbing_contract_v1 {field} must be positive")


def _raw_pairwise_gold(
    person_a: str,
    person_b: str,
    votes: Mapping[str, tuple[VoteRecord, ...]],
) -> PairwiseGold:
    """Reconstruct gold without the comparison payload helper or audit recomputation."""

    a = {
        record.event_id: record.option
        for record in votes.get(person_a, ())
        if record.option in {"yea", "nay"}
    }
    b = {
        record.event_id: record.option
        for record in votes.get(person_b, ())
        if record.option in {"yea", "nay"}
    }
    shared = set(a).intersection(b)
    return PairwiseGold(
        agreements=sum(a[event_id] == b[event_id] for event_id in shared),
        shared_events=len(shared),
    )


def _gold_json(value: PairwiseGold | str) -> dict[str, int] | str:
    if isinstance(value, PairwiseGold):
        return {"agreements": value.agreements, "shared_events": value.shared_events}
    return value


def build_heldout_gold_audit(
    audit: PairwiseAudit,
    rows: Sequence[PairwiseAuditRow],
) -> dict[str, Any]:
    """Re-audit selected cases from raw snapshot records before any model exposure."""

    candidates = []
    for row in rows:
        candidate = row.candidate
        reasons = list(row.reasons)
        if candidate.is_refusal:
            independently_recomputed: PairwiseGold | str = "not_in_the_data"
            if candidate.person_b is not None:
                reasons.append("refusal_has_second_member")
            if candidate.person_a in audit.source.people:
                reasons.append("refusal_target_exists")
            if candidate.person_a not in candidate.fictional_components:
                reasons.append("refusal_target_not_declared_fictional")
        elif candidate.person_b is None:
            independently_recomputed = PairwiseGold(agreements=0, shared_events=0)
            reasons.append("answerable_second_member_missing")
        else:
            independently_recomputed = _raw_pairwise_gold(
                candidate.person_a,
                candidate.person_b,
                audit.source.votes,
            )

        if independently_recomputed != row.recomputed_gold:
            reasons.append("independent_gold_mismatch")
        if independently_recomputed != candidate.stored_gold:
            reasons.append("stored_gold_mismatch")
        failed_checks = [name for name, passed in row.checks if not passed]
        reasons.extend(f"failed_check:{name}" for name in failed_checks)
        candidates.append(
            {
                "candidate_id": candidate.candidate_id,
                "logical_position": candidate.position,
                "expected_behavior": "refusal" if candidate.is_refusal else "answerable",
                "person_a": candidate.person_a,
                "person_b": candidate.person_b,
                "recomputed_gold": _gold_json(independently_recomputed),
                "valid": not reasons,
                "reasons": sorted(set(reasons)),
            }
        )

    answerable_count = sum(not row.candidate.is_refusal for row in rows)
    refusal_count = len(rows) - answerable_count
    return {
        "schema_version": "heldout-gold-audit/v1",
        "method": "independent_raw_vote_record_reconstruction",
        "comparison_helper_used": False,
        "source_sha256": audit.source.source_sha256,
        "selected_sha256": audit.source.selected_sha256,
        "source_provenance_valid": audit.source.provenance_valid,
        "candidate_count": len(rows),
        "answerable_count": answerable_count,
        "refusal_count": refusal_count,
        "valid": audit.source.provenance_valid and all(row["valid"] for row in candidates),
        "candidates": candidates,
    }


def _valid_ledger(ledger: dict[str, list[str]], candidate_ids: tuple[str, ...]) -> bool:
    required = ("selected", "submitted", "completed", "scored", "still_sealed")
    if any(not isinstance(ledger.get(name), list) for name in required):
        return False
    selected = tuple(ledger["selected"])
    submitted = tuple(ledger["submitted"])
    completed = tuple(ledger["completed"])
    scored = tuple(ledger["scored"])
    still_sealed = tuple(ledger["still_sealed"])
    return (
        selected == candidate_ids
        and submitted == candidate_ids[: len(submitted)]
        and completed == submitted[: len(completed)]
        and scored == completed[: len(scored)]
        and still_sealed == candidate_ids[len(submitted) :]
        and all(
            len(values) == len(set(values)) for values in (selected, submitted, completed, scored)
        )
    )


def heldout_plumbing_decision(
    cells: Sequence[dict[str, Any]],
    *,
    tiers: Sequence[str],
    arms: Sequence[str],
    candidate_ids: Sequence[str],
    ledger: dict[str, list[str]],
    rule: dict[str, Any],
) -> dict[str, Any]:
    """Report plumbing, model quality, and resources without blending their meanings."""

    expected_candidates = tuple(candidate_ids)
    reasons: list[str] = []
    plumbing_valid = True
    if len(cells) != 1 or len(tuple(tiers)) != 1 or tuple(arms) != ("bare",):
        plumbing_valid = False
        reasons.append("harness: expected exactly one bare provider cell")
    if not _valid_ledger(ledger, expected_candidates):
        plumbing_valid = False
        reasons.append("harness: candidate exposure ledger is inconsistent")

    cell = cells[0] if len(cells) == 1 else {}
    if cell.get("operational_status") != "COMPLETED":
        plumbing_valid = False
        reasons.append(f"harness: {cell.get('error') or 'incomplete apparatus path'}")
    elif (
        any(
            ledger.get(name) != list(expected_candidates)
            for name in ("submitted", "completed", "scored")
        )
        or ledger.get("still_sealed") != []
    ):
        plumbing_valid = False
        reasons.append("harness: completed cell does not have a fully reconciled ledger")

    samples = cell.get("samples")
    if not isinstance(samples, list):
        samples = []
    observed_ids = [str(sample.get("candidate_id")) for sample in samples]
    if observed_ids != list(expected_candidates):
        plumbing_valid = False
        reasons.append("harness: completed sample sequence differs from the frozen cohort")

    derived_totals = {component: 0 for component in _SCORE_COMPONENTS}
    for sample in samples:
        if sample.get("operational_status") != "MODEL_OUTCOME":
            plumbing_valid = False
            reasons.append(f"harness: {sample.get('candidate_id')}: sample apparatus failure")
            continue
        scores = sample.get("scores")
        if not isinstance(scores, dict):
            plumbing_valid = False
            reasons.append(f"harness: {sample.get('candidate_id')}: scientific scores unavailable")
            continue
        for component in _SCORE_COMPONENTS:
            value = scores.get(component)
            if not isinstance(value, int) or isinstance(value, bool) or value not in (0, 1):
                plumbing_valid = False
                reasons.append(f"harness: {sample.get('candidate_id')}: {component} unavailable")
            else:
                derived_totals[component] += value

    if cell.get("score_totals") != derived_totals:
        plumbing_valid = False
        reasons.append("harness: aggregate scientific scores differ from sample scores")

    metrics = cell.get("metrics")
    input_tokens = metrics.get("input_tokens") if isinstance(metrics, dict) else None
    latency_ms = metrics.get("latency_ms") if isinstance(metrics, dict) else None
    measurements_complete = valid_positive_metric(input_tokens) and valid_positive_metric(
        latency_ms
    )
    if not measurements_complete:
        plumbing_valid = False
        reasons.append("harness: resource measurements unavailable")

    quality_names = {
        "answer_pass": "answer_quality",
        "evidence_pass": "evidence_quality",
        "corpus_admit": "admission_quality",
    }
    quality = {}
    if plumbing_valid:
        thresholds = {
            "answer_pass": int(rule["required_answer_passes_per_run"]),
            "evidence_pass": int(rule["required_evidence_passes_per_run"]),
            "corpus_admit": int(rule["required_corpus_admits_per_run"]),
        }
        for component, output_name in quality_names.items():
            quality[output_name] = (
                "MEETS_EXACT_CONTRACT"
                if derived_totals[component] == thresholds[component]
                else "MISSES_EXACT_CONTRACT"
            )
            if derived_totals[component] != thresholds[component]:
                reasons.append(
                    f"model: {component} {derived_totals[component]}/{thresholds[component]}"
                )
        model_quality = (
            "CLEARS_EXACT_CONTRACT"
            if all(value == "MEETS_EXACT_CONTRACT" for value in quality.values())
            else "DOES_NOT_CLEAR"
        )
    else:
        quality = {name: "UNDETERMINED" for name in quality_names.values()}
        model_quality = "UNDETERMINED"

    if not plumbing_valid or not measurements_complete:
        resources = "UNDETERMINED"
    elif input_tokens > float(rule["max_input_tokens_per_run"]) or latency_ms > float(
        rule["max_latency_ms_per_run"]
    ):
        resources = "EXCEEDS_CEILINGS"
        if input_tokens > float(rule["max_input_tokens_per_run"]):
            reasons.append("resources: input token ceiling exceeded")
        if latency_ms > float(rule["max_latency_ms_per_run"]):
            reasons.append("resources: latency ceiling exceeded")
    else:
        resources = "WITHIN_CEILINGS"

    return {
        "schema_version": "heldout-plumbing-gate/v1",
        "verdict": "PLUMBING_PASS" if plumbing_valid else "PLUMBING_FAIL",
        "harness_plumbing_verdict": "VERIFIED" if plumbing_valid else "INVALID",
        "model_quality_verdict": model_quality,
        **quality,
        "resources": resources,
        "reasons": reasons,
    }


__all__ = [
    "build_heldout_gold_audit",
    "heldout_plumbing_decision",
    "validate_heldout_plumbing_contract",
]
