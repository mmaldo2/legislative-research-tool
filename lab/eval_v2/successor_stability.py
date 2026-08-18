"""Validation and decisions for repeated frozen successor stability trials."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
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


__all__ = [
    "response_signature",
    "stability_decision",
    "valid_positive_metric",
    "validate_stability_contract",
]
