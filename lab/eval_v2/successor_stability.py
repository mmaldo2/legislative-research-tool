"""Validation and decisions for repeated frozen successor stability trials."""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Hashable, Sequence
from typing import Any


def response_signature(value: object) -> str:
    """Return a representation-independent signature for a structured response."""

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            pass
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def valid_positive_metric(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def validate_stability_contract(
    *,
    arms: Sequence[str],
    repetitions: int,
    sample_count: int,
    rule: dict[str, Any],
    bare_arm: str,
) -> None:
    if tuple(arms) != (bare_arm,):
        raise ValueError("stability_contract requires the bare arm only")
    if repetitions < 2:
        raise ValueError("stability_contract requires at least two repetitions")
    if rule.get("required_answer_passes_per_run") != sample_count:
        raise ValueError(
            "stability_contract required_answer_passes_per_run must equal the sample count"
        )
    for field in ("max_input_tokens_per_run", "max_latency_ms_per_run"):
        value = rule.get(field)
        if not valid_positive_metric(value):
            raise ValueError(f"stability_contract {field} must be positive")


def validate_stability_contract_v2(
    *,
    arms: Sequence[str],
    repetitions: int,
    sample_count: int,
    rule: dict[str, Any],
    bare_arm: str,
) -> None:
    """Validate the explicit scientific and serving thresholds for gate v2."""

    if tuple(arms) != (bare_arm,):
        raise ValueError("stability_contract_v2 requires the bare arm only")
    if repetitions < 2:
        raise ValueError("stability_contract_v2 requires at least two repetitions")
    for field in (
        "required_answer_passes_per_run",
        "required_evidence_passes_per_run",
        "required_corpus_admits_per_run",
    ):
        value = rule.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value != sample_count:
            raise ValueError(f"stability_contract_v2 {field} must equal the sample count")
    for field in ("max_input_tokens_per_run", "max_latency_ms_per_run"):
        value = rule.get(field)
        if not valid_positive_metric(value):
            raise ValueError(f"stability_contract_v2 {field} must be positive")


def stability_decision(
    cells: Sequence[dict[str, Any]],
    *,
    tiers: Sequence[str],
    arms: Sequence[str],
    repetitions: int,
    candidate_ids: Sequence[str],
    rule: dict[str, Any],
) -> dict[str, Any]:
    """Separate serving stability, repeatability, quality, and resource compliance."""

    by_key = {
        (str(cell.get("arm")), str(cell.get("tier")), int(cell.get("repetition", 1))): cell
        for cell in cells
    }
    expected_candidates = tuple(candidate_ids)
    expected_candidate_set = set(expected_candidates)
    required_answer_passes = int(rule["required_answer_passes_per_run"])
    max_input_tokens = float(rule["max_input_tokens_per_run"])
    max_latency_ms = float(rule["max_latency_ms_per_run"])
    reasons: list[str] = []
    apparatus_stable = True
    measurements_complete = True
    resources_within_ceilings = True
    quality_met = True
    signatures: dict[str, list[tuple[str, str, str]]] = {
        candidate_id: [] for candidate_id in expected_candidates
    }

    for tier in tiers:
        for arm in arms:
            for repetition in range(1, repetitions + 1):
                label = f"{arm}/{tier}/r{repetition:02d}"
                cell = by_key.get((arm, tier, repetition))
                if not cell or cell.get("operational_status") != "COMPLETED":
                    apparatus_stable = False
                    measurements_complete = False
                    reasons.append(f"{label}: incomplete apparatus path")
                    continue

                scores = cell.get("score_totals") or {}
                if scores.get("answer_pass") != required_answer_passes:
                    quality_met = False
                    reasons.append(f"{label}: exact answer contract not met")

                metrics = cell.get("metrics") or {}
                for metric, ceiling, description in (
                    ("input_tokens", max_input_tokens, "input token"),
                    ("latency_ms", max_latency_ms, "latency"),
                ):
                    value = metrics.get(metric)
                    if not valid_positive_metric(value):
                        measurements_complete = False
                        reasons.append(f"{label}: {description} measurement unavailable")
                    elif value > ceiling:
                        resources_within_ceilings = False
                        reasons.append(f"{label}: {description} ceiling exceeded")

                samples = cell.get("samples") or []
                observed_ids = [str(sample.get("candidate_id")) for sample in samples]
                if len(observed_ids) != len(expected_candidates) or set(observed_ids) != (
                    expected_candidate_set
                ):
                    apparatus_stable = False
                    reasons.append(f"{label}: frozen candidate set changed")
                    continue
                for sample in samples:
                    candidate_id = str(sample["candidate_id"])
                    if sample.get("operational_status") != "MODEL_OUTCOME":
                        apparatus_stable = False
                        reasons.append(f"{label}/{candidate_id}: sample apparatus failure")
                        continue
                    signatures[candidate_id].append(
                        (
                            str(sample.get("runtime_status")),
                            response_signature(sample.get("response")),
                            response_signature(sample.get("scores")),
                        )
                    )

    if apparatus_stable:
        model_consistent = all(
            len(candidate_signatures) == len(tiers) * len(arms) * repetitions
            and len(set(candidate_signatures)) == 1
            for candidate_signatures in signatures.values()
        )
        if not model_consistent:
            reasons.append("model outcomes varied across frozen repetitions")
        consistency = "CONSISTENT" if model_consistent else "INCONSISTENT"
        quality = "MEETS_EXACT_ANSWER_CONTRACT" if quality_met else "MISSES_EXACT_ANSWER_CONTRACT"
    else:
        model_consistent = False
        consistency = "UNDETERMINED"
        quality = "UNDETERMINED"

    resources = (
        "UNDETERMINED"
        if not measurements_complete
        else ("WITHIN_CEILINGS" if resources_within_ceilings else "EXCEEDS_CEILINGS")
    )
    continue_with_qwen = (
        apparatus_stable and model_consistent and quality_met and resources == "WITHIN_CEILINGS"
    )
    return {
        "verdict": "CONTINUE_WITH_QWEN" if continue_with_qwen else "STOP_OR_REVISE",
        "apparatus": "STABLE" if apparatus_stable else "UNSTABLE",
        "model_consistency": consistency,
        "quality": quality,
        "resources": resources,
        "reasons": reasons,
    }


_SCIENTIFIC_METADATA_FIELDS = (
    "answer_verdict",
    "evidence_qualification",
    "corpus_admission",
    "evidence_state",
    "owner",
)


def _consistency_status(
    signatures: dict[str, list[Hashable]],
    *,
    expected_observations: int,
    complete: bool,
    reason_scope: str,
    description: str,
    reasons: list[str],
) -> str:
    if not complete:
        return "UNDETERMINED"
    consistent = True
    for candidate_id, candidate_signatures in signatures.items():
        candidate_consistent = (
            len(candidate_signatures) == expected_observations
            and len(set(candidate_signatures)) == 1
        )
        if not candidate_consistent:
            consistent = False
            reasons.append(
                f"{reason_scope}: {candidate_id}: {description} varied across frozen repetitions"
            )
    return "CONSISTENT" if consistent else "INCONSISTENT"


def stability_decision_v2(
    cells: Sequence[dict[str, Any]],
    *,
    tiers: Sequence[str],
    arms: Sequence[str],
    repetitions: int,
    candidate_ids: Sequence[str],
    rule: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate serving stability and scientific validity as independent contracts."""

    expected_candidates = tuple(candidate_ids)
    expected_candidate_set = set(expected_candidates)
    expected_observations = len(tiers) * len(arms) * repetitions
    required_totals = {
        "answer_pass": int(rule["required_answer_passes_per_run"]),
        "evidence_pass": int(rule["required_evidence_passes_per_run"]),
        "corpus_admit": int(rule["required_corpus_admits_per_run"]),
    }
    max_input_tokens = float(rule["max_input_tokens_per_run"])
    max_latency_ms = float(rule["max_latency_ms_per_run"])
    reasons: list[str] = []
    apparatus_stable = bool(expected_candidates)
    if not expected_candidates:
        reasons.append("apparatus: no frozen candidate IDs were provided")
    measurements_complete = True
    resources_within_ceilings = True
    quality_met = {component: True for component in required_totals}
    score_complete = {component: True for component in required_totals}
    metadata_complete = True
    outcomes: dict[str, list[Hashable]] = {candidate_id: [] for candidate_id in expected_candidates}
    score_signatures: dict[str, dict[str, list[Hashable]]] = {
        component: {candidate_id: [] for candidate_id in expected_candidates}
        for component in required_totals
    }
    evidence_paths: dict[str, list[Hashable]] = {
        candidate_id: [] for candidate_id in expected_candidates
    }

    cell_keys = [
        (str(cell.get("arm")), str(cell.get("tier")), int(cell.get("repetition", 1)))
        for cell in cells
    ]
    duplicate_keys = {key for key, count in Counter(cell_keys).items() if count > 1}
    if duplicate_keys:
        apparatus_stable = False
        reasons.extend(
            f"apparatus: {arm}/{tier}/r{repetition:02d}: duplicate cell"
            for arm, tier, repetition in sorted(duplicate_keys)
        )
    by_key = {key: cell for key, cell in zip(cell_keys, cells, strict=True)}

    for tier in tiers:
        for arm in arms:
            for repetition in range(1, repetitions + 1):
                label = f"{arm}/{tier}/r{repetition:02d}"
                cell = by_key.get((arm, tier, repetition))
                if not cell or cell.get("operational_status") != "COMPLETED":
                    apparatus_stable = False
                    measurements_complete = False
                    reasons.append(f"apparatus: {label}: incomplete apparatus path")
                    continue

                scores = cell.get("score_totals") or {}
                for component, required_total in required_totals.items():
                    if scores.get(component) != required_total:
                        quality_met[component] = False
                        quality_name = {
                            "answer_pass": "answer",
                            "evidence_pass": "evidence",
                            "corpus_admit": "admission",
                        }[component]
                        reasons.append(
                            f"scientific_harness: {label}: exact {quality_name} contract not met"
                        )

                metrics = cell.get("metrics") or {}
                for metric, ceiling, description in (
                    ("input_tokens", max_input_tokens, "input token"),
                    ("latency_ms", max_latency_ms, "latency"),
                ):
                    value = metrics.get(metric)
                    if not valid_positive_metric(value):
                        measurements_complete = False
                        reasons.append(f"resources: {label}: {description} measurement unavailable")
                    elif value > ceiling:
                        resources_within_ceilings = False
                        reasons.append(f"resources: {label}: {description} ceiling exceeded")

                samples = cell.get("samples") or []
                observed_ids = [str(sample.get("candidate_id")) for sample in samples]
                if len(observed_ids) != len(expected_candidates) or set(observed_ids) != (
                    expected_candidate_set
                ):
                    apparatus_stable = False
                    reasons.append(f"apparatus: {label}: frozen candidate set changed")
                    continue

                for sample in samples:
                    candidate_id = str(sample["candidate_id"])
                    sample_label = f"{label}/{candidate_id}"
                    if sample.get("operational_status") != "MODEL_OUTCOME":
                        apparatus_stable = False
                        reasons.append(f"apparatus: {sample_label}: sample apparatus failure")
                        continue
                    runtime_status = sample.get("runtime_status")
                    if not isinstance(runtime_status, str) or not runtime_status:
                        apparatus_stable = False
                        reasons.append(f"apparatus: {sample_label}: runtime status unavailable")
                        continue
                    if "response" not in sample or sample.get("response") is None:
                        apparatus_stable = False
                        reasons.append(f"apparatus: {sample_label}: canonical response unavailable")
                        continue
                    outcomes[candidate_id].append(
                        (runtime_status, response_signature(sample.get("response")))
                    )

                    sample_scores = sample.get("scores")
                    for component in required_totals:
                        value = (
                            sample_scores.get(component)
                            if isinstance(sample_scores, dict)
                            else None
                        )
                        if (
                            not isinstance(value, int)
                            or isinstance(value, bool)
                            or value not in (0, 1)
                        ):
                            score_complete[component] = False
                            reasons.append(
                                f"scientific_harness: {sample_label}: {component} unavailable"
                            )
                        else:
                            score_signatures[component][candidate_id].append(value)

                    metadata = sample.get("score_metadata")
                    if not isinstance(metadata, dict) or any(
                        not isinstance(metadata.get(field), str) or not metadata[field]
                        for field in _SCIENTIFIC_METADATA_FIELDS
                    ):
                        metadata_complete = False
                        reasons.append(
                            f"scientific_harness: {sample_label}: "
                            "canonical scientific metadata unavailable"
                        )
                    else:
                        evidence_paths[candidate_id].append(
                            tuple(metadata[field] for field in _SCIENTIFIC_METADATA_FIELDS)
                        )

    consistency_fields = (
        "outcome_consistency",
        "answer_score_consistency",
        "evidence_score_consistency",
        "admission_consistency",
        "evidence_path_consistency",
    )
    if not apparatus_stable:
        consistency = {field: "UNDETERMINED" for field in consistency_fields}
        quality = {
            "answer_quality": "UNDETERMINED",
            "evidence_quality": "UNDETERMINED",
            "admission_quality": "UNDETERMINED",
        }
        serving_stable = False
        scientific_valid = False
    else:
        consistency = {
            "outcome_consistency": _consistency_status(
                outcomes,
                expected_observations=expected_observations,
                complete=True,
                reason_scope="qwen_serving",
                description="runtime status or canonical response",
                reasons=reasons,
            ),
            "answer_score_consistency": _consistency_status(
                score_signatures["answer_pass"],
                expected_observations=expected_observations,
                complete=score_complete["answer_pass"],
                reason_scope="scientific_harness",
                description="answer score",
                reasons=reasons,
            ),
            "evidence_score_consistency": _consistency_status(
                score_signatures["evidence_pass"],
                expected_observations=expected_observations,
                complete=score_complete["evidence_pass"],
                reason_scope="scientific_harness",
                description="evidence score",
                reasons=reasons,
            ),
            "admission_consistency": _consistency_status(
                score_signatures["corpus_admit"],
                expected_observations=expected_observations,
                complete=score_complete["corpus_admit"],
                reason_scope="scientific_harness",
                description="corpus admission score",
                reasons=reasons,
            ),
            "evidence_path_consistency": _consistency_status(
                evidence_paths,
                expected_observations=expected_observations,
                complete=metadata_complete,
                reason_scope="scientific_harness",
                description="canonical scientific evidence path",
                reasons=reasons,
            ),
        }
        quality = {
            "answer_quality": (
                "MEETS_EXACT_ANSWER_CONTRACT"
                if quality_met["answer_pass"]
                else "MISSES_EXACT_ANSWER_CONTRACT"
            ),
            "evidence_quality": (
                "MEETS_EXACT_EVIDENCE_CONTRACT"
                if quality_met["evidence_pass"]
                else "MISSES_EXACT_EVIDENCE_CONTRACT"
            ),
            "admission_quality": (
                "MEETS_EXACT_ADMISSION_CONTRACT"
                if quality_met["corpus_admit"]
                else "MISSES_EXACT_ADMISSION_CONTRACT"
            ),
        }
        serving_stable = consistency["outcome_consistency"] == "CONSISTENT"
        scientific_valid = all(
            consistency[field] == "CONSISTENT"
            for field in consistency_fields
            if field != "outcome_consistency"
        ) and all(value.startswith("MEETS_") for value in quality.values())

    resources = (
        "UNDETERMINED"
        if not measurements_complete
        else ("WITHIN_CEILINGS" if resources_within_ceilings else "EXCEEDS_CEILINGS")
    )
    continue_with_qwen = serving_stable and scientific_valid and resources == "WITHIN_CEILINGS"
    return {
        "schema_version": "stability-gate/v2",
        "verdict": "CONTINUE_WITH_QWEN" if continue_with_qwen else "STOP_OR_REVISE",
        "qwen_serving_verdict": "SERVING_STABLE" if serving_stable else "SERVING_UNSTABLE",
        "scientific_harness_verdict": (
            "SCIENTIFICALLY_VALID" if scientific_valid else "SCIENTIFICALLY_INVALID"
        ),
        "apparatus": "STABLE" if apparatus_stable else "UNSTABLE",
        **consistency,
        **quality,
        "resources": resources,
        "reasons": reasons,
    }


__all__ = [
    "response_signature",
    "stability_decision",
    "stability_decision_v2",
    "valid_positive_metric",
    "validate_stability_contract",
    "validate_stability_contract_v2",
]
