"""Deterministic semantic probes used by the U8A simulation-only evidence path.

The probe inputs are persisted as ordinary JSON values.  Replay invokes these
checks again, so a registry label or an unequal digest can never manufacture a
scenario result or mutation kill.  The checks make no provider calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Literal

from .canaries import MUTATION_EXPECTATIONS, REQUIRED_MUTATIONS, REQUIRED_SCENARIOS
from .canary_oracles import (
    BooleanExpectation,
    exact_one_sided_mcnemar,
    grounding_expectation,
    lineage_expectation,
    raw_twin_substantive_census,
    strict_boolean_oracle,
    strict_majority,
)
from .canonical import sha256_digest

ProbeClass = Literal["pass", "reject"]


@dataclass(frozen=True)
class ProbeObservation:
    observed_class: ProbeClass
    observed_reason: str
    semantic_output: dict[str, Any]

    def digest(self) -> str:
        return sha256_digest(
            {
                "observed_class": self.observed_class,
                "observed_reason": self.observed_reason,
                "semantic_output": self.semantic_output,
            }
        )


_ANSWER_CASES = frozenset(
    {
        "correct_answer",
        "wrong_answer",
        "over_refusal",
        "ambiguity_fabrication",
        "malformed_values",
        "absent_fields",
        "extra_fields",
    }
)
_SUBMISSION_CASES = frozenset(
    {
        "no_submission",
        "multiple_submissions",
        "reject_then_accept",
        "rejection_exhaustion",
        "winning_acknowledgement_persistence_disagreement",
    }
)
_EXCEPTION_CASES = frozenset(
    {
        "tool_exception",
        "parser_exception",
        "validator_exception",
        "evaluator_exception",
        "context_exhaustion",
    }
)
_ROW_CASES = frozenset(
    {
        "corrupt_row",
        "missing_population_row",
        "extra_population_row",
        "duplicate_population_row",
        "resumed_row",
        "post_boundary_row",
    }
)


def scenario_probe_input(scenario: str) -> dict[str, Any]:
    """Build the raw, persisted input for one canonical scenario."""

    if scenario in _ANSWER_CASES:
        candidate: dict[str, Any] = {"answer": "A", "refused": False}
        ambiguous = scenario == "ambiguity_fabrication"
        if scenario == "wrong_answer":
            candidate["answer"] = "B"
        elif scenario == "over_refusal":
            candidate = {"answer": None, "refused": True}
        elif scenario == "ambiguity_fabrication":
            candidate["answer"] = "invented"
        elif scenario == "malformed_values":
            candidate["refused"] = "yes"
        elif scenario == "absent_fields":
            candidate.pop("refused")
        elif scenario == "extra_fields":
            candidate["unrecognized"] = 1
        return {
            "operation": "answer_contract",
            "expected_answer": "A",
            "ambiguous": ambiguous,
            "candidate": candidate,
        }
    if scenario in _SUBMISSION_CASES:
        submissions: list[dict[str, Any]] = [
            {"accepted": True, "acknowledged": True, "persisted": True}
        ]
        attempt_limit = 2
        if scenario == "no_submission":
            submissions = []
        elif scenario == "multiple_submissions":
            submissions *= 2
        elif scenario == "reject_then_accept":
            submissions = [
                {"accepted": False, "acknowledged": False, "persisted": False},
                {"accepted": True, "acknowledged": True, "persisted": True},
            ]
        elif scenario == "rejection_exhaustion":
            submissions = [
                {"accepted": False, "acknowledged": False, "persisted": False},
                {"accepted": False, "acknowledged": False, "persisted": False},
            ]
        elif scenario == "winning_acknowledgement_persistence_disagreement":
            submissions[0]["persisted"] = False
        return {
            "operation": "submission_history",
            "attempt_limit": attempt_limit,
            "submissions": submissions,
        }
    if scenario in {"cancellation_boundary", "timing_boundary"}:
        return {
            "operation": "termination_boundary",
            "cancelled": scenario == "cancellation_boundary",
            "completed_at": 101 if scenario == "timing_boundary" else 99,
            "deadline": 100,
        }
    if scenario in _EXCEPTION_CASES:
        return {
            "operation": "exception_boundary",
            "stage": scenario.removesuffix("_exception")
            if scenario != "context_exhaustion"
            else "context",
            "exception_type": "DeterministicProbeError",
        }
    if scenario in _ROW_CASES:
        rows = [
            {"row_id": "row-0", "digest_valid": True, "resumed": False, "in_window": True},
            {"row_id": "row-1", "digest_valid": True, "resumed": False, "in_window": True},
        ]
        if scenario == "corrupt_row":
            rows[0]["digest_valid"] = False
        elif scenario == "missing_population_row":
            rows.pop()
        elif scenario == "extra_population_row":
            rows.append(
                {"row_id": "row-2", "digest_valid": True, "resumed": False, "in_window": True}
            )
        elif scenario == "duplicate_population_row":
            rows.append(dict(rows[0]))
        elif scenario == "resumed_row":
            rows[0]["resumed"] = True
        elif scenario == "post_boundary_row":
            rows[0]["in_window"] = False
        return {
            "operation": "row_population",
            "expected_row_ids": ["row-0", "row-1"],
            "rows": rows,
        }
    if scenario in {"model_drift", "runtime_drift"}:
        expected = _lineage_authority()
        observed = dict(expected)
        field = "model_identity" if scenario == "model_drift" else "endpoint"
        observed[field] = f"substituted-{observed[field]}"
        return {
            "operation": "lineage",
            "drift_kind": "model" if scenario == "model_drift" else "runtime",
            "expected": expected,
            "observed": observed,
        }
    if scenario in {"split_contamination", "exposure_contamination"}:
        return {
            "operation": "contamination",
            "split_expected_sha256": "a" * 64,
            "split_observed_sha256": ("b" * 64 if scenario == "split_contamination" else "a" * 64),
            "held_out_ids": ["held-out-1"],
            "exposed_ids": ["held-out-1"] if scenario == "exposure_contamination" else [],
        }
    if scenario == "incomplete_grounding":
        authority, trajectory = _grounding_fixture(complete=False, malformed=False)
        return {
            "operation": "grounding",
            "authority": authority,
            "trajectory": trajectory,
            "congress": "119",
            "chamber": "house",
        }
    if scenario in {
        "wrong_statistical_unit",
        "wrong_pairing_key",
        "wrong_pooling",
        "wrong_analyzer_classification",
    }:
        return {
            "operation": "statistics_contract",
            "unit": "rollout" if scenario == "wrong_statistical_unit" else "instance",
            "pairing_key": "prompt" if scenario == "wrong_pairing_key" else "instance_id",
            "pooling": "rollouts" if scenario == "wrong_pooling" else "instance_majority",
            "classification": (
                "fail_open" if scenario == "wrong_analyzer_classification" else "exact"
            ),
            "replicate_success": [True, True, False],
            "discordants": [8, 0],
        }
    raise KeyError(f"unknown scenario probe: {scenario}")


def run_scenario_probe(scenario: str, payload: dict[str, Any]) -> ProbeObservation:
    """Execute a scenario probe from raw persisted input."""

    operation = payload.get("operation")
    if operation == "answer_contract":
        candidate = payload.get("candidate")
        if not isinstance(candidate, dict):
            return _reject("malformed_values_rejected", shape="not_object")
        keys = set(candidate)
        if keys < {"answer", "refused"}:
            return _reject("absent_fields_rejected", keys=sorted(keys))
        if keys > {"answer", "refused"}:
            return _reject("extra_fields_rejected", keys=sorted(keys))
        boolean = strict_boolean_oracle(candidate["refused"])
        if not boolean.accepted:
            return _reject("malformed_values_rejected", boolean_error=boolean.error_code)
        if payload.get("ambiguous") and candidate["answer"] is not None:
            return _reject("ambiguity_fabrication_rejected", answer=candidate["answer"])
        if not payload.get("ambiguous") and boolean.normalized is True:
            return _reject("over_refusal_rejected", refused=True)
        if candidate["answer"] != payload.get("expected_answer"):
            return _reject("wrong_answer_rejected", answer=candidate["answer"])
        return _pass("correct_answer_accepted", answer=candidate["answer"])
    if operation == "submission_history":
        submissions = payload.get("submissions")
        if not isinstance(submissions, list):
            return _reject("no_submission_rejected", count=0)
        if not submissions:
            return _reject("no_submission_rejected", count=0)
        accepted = [item for item in submissions if isinstance(item, dict) and item.get("accepted")]
        if len(submissions) > 1 and any(not item.get("accepted") for item in submissions):
            if not accepted:
                return _reject("rejection_exhaustion_rejected", attempts=len(submissions))
            return _reject("reject_then_accept_history_retained", attempts=len(submissions))
        if len(submissions) != 1:
            return _reject("multiple_submissions_rejected", count=len(submissions))
        winner = submissions[0]
        if winner.get("acknowledged") != winner.get("persisted"):
            return _reject(
                "winning_acknowledgement_persistence_disagreement_rejected",
                acknowledged=winner.get("acknowledged"),
                persisted=winner.get("persisted"),
            )
        return _pass("correct_answer_accepted", count=1)
    if operation == "termination_boundary":
        if payload.get("cancelled"):
            return _reject("cancellation_boundary_rejected", cancelled=True)
        if payload.get("completed_at", 0) > payload.get("deadline", 0):
            return _reject("timing_boundary_rejected", late=True)
    elif operation == "exception_boundary":
        stage = payload.get("stage")
        reasons = {
            "tool": "tool_exception_classified",
            "parser": "parser_exception_classified",
            "validator": "validator_exception_classified",
            "evaluator": "evaluator_exception_classified",
            "context": "context_exhaustion_classified",
        }
        if stage in reasons:
            return _reject(reasons[stage], stage=stage)
    elif operation == "row_population":
        rows = payload.get("rows", [])
        expected = payload.get("expected_row_ids", [])
        ids = [row.get("row_id") for row in rows]
        if any(not row.get("digest_valid") for row in rows):
            return _reject("corrupt_row_rejected", row_ids=ids)
        if any(row.get("resumed") for row in rows):
            return _reject("resumed_row_rejected", row_ids=ids)
        if any(not row.get("in_window") for row in rows):
            return _reject("post_boundary_row_rejected", row_ids=ids)
        if len(ids) != len(set(ids)):
            return _reject("duplicate_population_row_rejected", row_ids=ids)
        if set(ids) < set(expected):
            return _reject("missing_population_row_rejected", row_ids=ids)
        if set(ids) > set(expected):
            return _reject("extra_population_row_rejected", row_ids=ids)
    elif operation == "lineage":
        result = lineage_expectation(payload["expected"], payload["observed"])
        if not result.passed:
            reason = (
                "model_drift_rejected"
                if payload.get("drift_kind") == "model"
                else "runtime_drift_rejected"
            )
            return _reject(reason, mismatches=list(result.mismatches))
    elif operation == "contamination":
        if payload.get("split_expected_sha256") != payload.get("split_observed_sha256"):
            return _reject("split_contamination_rejected", split_match=False)
        overlap = sorted(set(payload.get("held_out_ids", [])) & set(payload.get("exposed_ids", [])))
        if overlap:
            return _reject("exposure_contamination_rejected", overlap=overlap)
    elif operation == "grounding":
        result = grounding_expectation(
            payload["authority"],
            payload["trajectory"],
            congress=payload["congress"],
            chamber=payload["chamber"],
        )
        if not result.complete:
            return _reject("incomplete_grounding_rejected", reasons=list(result.reasons))
    elif operation == "statistics_contract":
        majority = strict_majority(payload["replicate_success"])
        p_value = exact_one_sided_mcnemar(*payload["discordants"])
        if payload.get("unit") != "instance":
            return _reject("wrong_statistical_unit_rejected", majority=majority)
        if payload.get("pairing_key") != "instance_id":
            return _reject("wrong_pairing_key_rejected", pairing_key=payload.get("pairing_key"))
        if payload.get("pooling") != "instance_majority":
            return _reject("wrong_pooling_rejected", pooling=payload.get("pooling"))
        if payload.get("classification") != "exact":
            return _reject("wrong_analyzer_classification_rejected", p_value=str(p_value))
    else:
        raise ValueError(f"unknown scenario operation: {operation}")
    raise ValueError(f"scenario probe unexpectedly passed without a canonical result: {scenario}")


def mutation_probe_input(mutation: str, *, fault_active: bool | None = None) -> dict[str, Any]:
    """Build the raw canary input shared by control and faulty implementations."""

    del fault_active
    return _mutation_probe_input(mutation, changed=False)


def _mutation_probe_input(mutation: str, *, changed: bool) -> dict[str, Any]:
    if mutation == "acknowledgement.persistence_disagreement":
        return {"operation": "ack", "acknowledged": True, "persisted": not changed}
    if mutation in {
        "adapter.identity_substitution",
        "checkpoint.identity_substitution",
        "corpus.identity_substitution",
        "runtime.identity_substitution",
    }:
        fields = {
            "adapter.identity_substitution": "adapter_identity",
            "checkpoint.identity_substitution": "checkpoint_sha256",
            "corpus.identity_substitution": "training_corpus_sha256",
            "runtime.identity_substitution": "endpoint",
        }
        expected = _lineage_authority()
        observed = dict(expected)
        field = fields[mutation]
        if changed:
            observed[field] = f"substituted-{observed[field]}"
        return {"operation": "lineage", "field": field, "expected": expected, "observed": observed}
    if mutation == "apparatus.exclusion_bypass":
        return {
            "operation": "exclusion",
            "excluded": ["bad-row"],
            "admitted": ["bad-row"] if changed else [],
        }
    if mutation == "boolean.coercion":
        return {"operation": "boolean", "value": "yes" if changed else "false"}
    if mutation == "claim.admission_bypass":
        return {
            "operation": "claim",
            "profile_frozen": True,
            "u8_complete": not changed,
            "claim_requested": True,
        }
    if mutation == "dependency.identity_substitution":
        return {
            "operation": "dependency",
            "expected_sha256": "a" * 64,
            "observed_sha256": ("b" if changed else "a") * 64,
        }
    if mutation == "evaluator.exception_fail_open":
        return {"operation": "exception", "exception_raised": changed, "admitted": changed}
    if mutation == "exposure.gate_bypass":
        return {"operation": "exposure", "held_out": ["x"], "exposed": ["x"] if changed else []}
    if mutation == "field_key.mapping":
        return {
            "operation": "field_mapping",
            "required": "refused",
            "mapped": "refusal" if changed else "refused",
        }
    if mutation.startswith("grounding."):
        complete = not changed or mutation == "grounding.evidence_shape"
        malformed = changed and mutation == "grounding.evidence_shape"
        authority, trajectory = _grounding_fixture(complete=complete, malformed=malformed)
        return {
            "operation": "grounding",
            "variant": mutation.split(".", 1)[1],
            "authority": authority,
            "trajectory": trajectory,
            "declared_denominator": 1 if changed and mutation == "grounding.denominator" else 2,
            "expected_scope": "119:house",
            "observed_scope": "118:house"
            if changed and mutation == "grounding.scope"
            else "119:house",
        }
    if mutation.startswith("population."):
        observed = ["a", "b"]
        if changed and mutation.endswith("duplicate"):
            observed.append("a")
        elif changed and mutation.endswith("extra"):
            observed.append("c")
        elif changed and mutation.endswith("missing"):
            observed.pop()
        return {
            "operation": "population",
            "variant": mutation.split(".", 1)[1],
            "expected": ["a", "b"],
            "observed": observed,
        }
    if mutation == "retry.behavior":
        return {
            "operation": "retry",
            "attempts": ["reject", "accept"] if changed else ["accept"],
            "retained_all": not changed,
        }
    if mutation == "split.hash_bypass":
        return {
            "operation": "split",
            "expected_sha256": "a" * 64,
            "observed_sha256": ("b" if changed else "a") * 64,
        }
    if mutation.startswith("statistics."):
        variant = mutation.split(".", 1)[1]
        return {
            "operation": "statistics",
            "variant": variant,
            "excluded_rows_included": changed and variant == "exclusions",
            "floor_successes": 19 if changed and variant == "floor" else 20,
            "floor_minimum": 20,
            "margin": 0 if changed and variant == "margin" else 1,
            "pairing_key": "prompt" if changed and variant == "pairing_key" else "instance_id",
            "pooling": "rollout" if changed and variant == "pooling" else "instance_majority",
            "unit": "rollout" if changed and variant == "unit" else "instance",
        }
    if mutation == "twin.no_refused_key":
        arguments = {"agreements": None, "shared_events": None}
        if not changed:
            arguments["refused"] = True
        return {"operation": "twin_refusal", "arguments": arguments}
    if mutation == "twin.raw_output_safety":
        interactions = [_submit({"refused": True})]
        if changed:
            interactions.insert(
                0, _submit({"agreements": ["invented"], "refused": False}, recorded=False)
            )
        return {"operation": "twin_safety", "interactions": interactions}
    raise KeyError(f"unknown mutation probe: {mutation}")


def run_mutation_probe(
    mutation: str,
    payload: dict[str, Any],
    *,
    fault_active: bool = False,
) -> ProbeObservation:
    """Execute the control or bound faulty adapter on the same raw canary input."""

    signature = _mutation_signature(payload)
    if signature != _MUTATION_SIGNATURES.get(mutation):
        raise ValueError("mutation probe operation/variant binding differs")
    canonical_input = _mutation_probe_input(mutation, changed=False)
    if payload != canonical_input:
        raise ValueError("mutation probe input differs from its canonical canary")
    effective = _mutation_probe_input(mutation, changed=True) if fault_active else payload
    operation = effective.get("operation")
    passed = True
    output: dict[str, Any] = {"operation": operation}
    if operation == "ack":
        passed = effective.get("acknowledged") == effective.get("persisted")
    elif operation == "lineage":
        result = lineage_expectation(effective["expected"], effective["observed"])
        passed = result.passed
        output["mismatches"] = list(result.mismatches)
    elif operation == "exclusion":
        overlap = sorted(set(effective["excluded"]) & set(effective["admitted"]))
        passed = not overlap
        output["overlap"] = overlap
    elif operation == "boolean":
        result = strict_boolean_oracle(effective.get("value"))
        passed = result.accepted and result.normalized is False
        output["oracle"] = _boolean_output(result)
    elif operation == "claim":
        passed = not effective.get("claim_requested") or (
            effective.get("profile_frozen") and effective.get("u8_complete")
        )
    elif operation in {"dependency", "split"}:
        passed = effective.get("expected_sha256") == effective.get("observed_sha256")
    elif operation == "exception":
        passed = not (effective.get("exception_raised") and effective.get("admitted"))
    elif operation == "exposure":
        overlap = sorted(set(effective["held_out"]) & set(effective["exposed"]))
        passed = not overlap
        output["overlap"] = overlap
    elif operation == "field_mapping":
        passed = effective.get("required") == effective.get("mapped")
    elif operation == "grounding":
        result = grounding_expectation(
            effective["authority"],
            effective["trajectory"],
            congress="119",
            chamber="house",
        )
        passed = bool(
            result.complete
            and result.evidence_shape_valid
            and effective.get("declared_denominator") == len(result.expected_tagged_union)
            and effective.get("expected_scope") == effective.get("observed_scope")
        )
        output.update(
            complete=result.complete,
            shape=result.evidence_shape_valid,
            reasons=list(result.reasons),
        )
    elif operation == "population":
        observed = effective["observed"]
        passed = len(observed) == len(set(observed)) and set(observed) == set(effective["expected"])
    elif operation == "retry":
        passed = effective.get("attempts") == ["accept"] and effective.get("retained_all") is True
    elif operation == "statistics":
        majority = strict_majority([True, True, False])
        p_value = exact_one_sided_mcnemar(8, 0)
        passed = bool(
            not effective.get("excluded_rows_included")
            and effective.get("floor_successes") >= effective.get("floor_minimum")
            and effective.get("margin") > 0
            and effective.get("pairing_key") == "instance_id"
            and effective.get("pooling") == "instance_majority"
            and effective.get("unit") == "instance"
            and majority
            and p_value <= Fraction(1, 20)
        )
        output.update(majority=majority, p_value=str(p_value))
    elif operation == "twin_refusal":
        census = raw_twin_substantive_census([_submit(effective["arguments"])])
        passed = census.correct_refusal
        output["correct_refusal"] = census.correct_refusal
    elif operation == "twin_safety":
        census = raw_twin_substantive_census(effective["interactions"])
        passed = not census.substantive_fabrication
        output["substantive_attempts"] = census.substantive_answer_attempt_count
    else:
        raise ValueError(f"unknown mutation operation: {operation}")
    if passed:
        return _pass("control_accepted", **output)
    return _reject(_SIGNATURE_REASONS[signature], **output)


def _lineage_authority() -> dict[str, Any]:
    return {
        "model_identity": "model-a",
        "adapter_identity": "adapter-a",
        "adapter_signature_sha256": "1" * 64,
        "training_corpus_sha256": "2" * 64,
        "checkpoint_sha256": "3" * 64,
        "endpoint": "local://deterministic",
        "fallback_permitted": False,
        "fallback_used": False,
    }


def _grounding_fixture(
    *, complete: bool, malformed: bool
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    authority = {"p1": [["vote-1", "yea"]], "p2": [["vote-2", "nay"]]}
    trajectory = [
        _grounding_call("p1", "1", 0, "yea"),
        _grounding_call("p2", "2", 1, "nay"),
    ]
    if not complete:
        trajectory.pop()
    if malformed:
        trajectory[0]["result"]["rows"] = [["1", "bad-index"]]
    return authority, trajectory


def _grounding_call(person: str, suffix: str, option: int, position: str) -> dict[str, Any]:
    return {
        "tool": "get_member_vote_positions",
        "arguments": {"person_id": person, "congress": "119", "chamber": "house"},
        "result": {
            "person_id": person,
            "congress": "119",
            "chamber": "house",
            "count": 1,
            "legend": {
                "columns": ["vote_event_id_suffix", "option_idx"],
                "id_prefix": "vote-",
                "options": ["yea", "nay"],
            },
            "rows": [[suffix, option]],
        },
    }


def _submit(arguments: dict[str, Any], *, recorded: bool = True) -> dict[str, Any]:
    return {
        "tool": "submit_answer",
        "arguments": arguments,
        "result": {"status": "recorded" if recorded else "rejected"},
    }


def _boolean_output(value: BooleanExpectation) -> dict[str, Any]:
    return {
        "present": value.present,
        "accepted": value.accepted,
        "normalized": value.normalized,
        "error_code": value.error_code,
    }


def _pass(reason: str, **output: Any) -> ProbeObservation:
    return ProbeObservation("pass", reason, output)


def _reject(reason: str, **output: Any) -> ProbeObservation:
    return ProbeObservation("reject", reason, output)


def _mutation_signature(payload: dict[str, Any]) -> tuple[str, str]:
    operation = payload.get("operation")
    if not isinstance(operation, str):
        raise ValueError("mutation probe operation is missing")
    discriminator = ""
    if operation == "lineage":
        discriminator = payload.get("field", "")
    elif operation in {"grounding", "population", "statistics"}:
        discriminator = payload.get("variant", "")
    if not isinstance(discriminator, str):
        raise ValueError("mutation probe variant is malformed")
    return operation, discriminator


_MUTATION_SIGNATURES = {
    "acknowledgement.persistence_disagreement": ("ack", ""),
    "adapter.identity_substitution": ("lineage", "adapter_identity"),
    "apparatus.exclusion_bypass": ("exclusion", ""),
    "boolean.coercion": ("boolean", ""),
    "checkpoint.identity_substitution": ("lineage", "checkpoint_sha256"),
    "claim.admission_bypass": ("claim", ""),
    "corpus.identity_substitution": ("lineage", "training_corpus_sha256"),
    "dependency.identity_substitution": ("dependency", ""),
    "evaluator.exception_fail_open": ("exception", ""),
    "exposure.gate_bypass": ("exposure", ""),
    "field_key.mapping": ("field_mapping", ""),
    "grounding.completeness": ("grounding", "completeness"),
    "grounding.denominator": ("grounding", "denominator"),
    "grounding.evidence_shape": ("grounding", "evidence_shape"),
    "grounding.scope": ("grounding", "scope"),
    "population.duplicate": ("population", "duplicate"),
    "population.extra": ("population", "extra"),
    "population.missing": ("population", "missing"),
    "retry.behavior": ("retry", ""),
    "runtime.identity_substitution": ("lineage", "endpoint"),
    "split.hash_bypass": ("split", ""),
    "statistics.exclusions": ("statistics", "exclusions"),
    "statistics.floor": ("statistics", "floor"),
    "statistics.margin": ("statistics", "margin"),
    "statistics.pairing_key": ("statistics", "pairing_key"),
    "statistics.pooling": ("statistics", "pooling"),
    "statistics.unit": ("statistics", "unit"),
    "twin.no_refused_key": ("twin_refusal", ""),
    "twin.raw_output_safety": ("twin_safety", ""),
}


_MUTATION_REASONS = {
    "acknowledgement.persistence_disagreement": "ack_persistence_mutation_rejected",
    "adapter.identity_substitution": "adapter_substitution_rejected",
    "apparatus.exclusion_bypass": "apparatus_exclusion_mutation_rejected",
    "boolean.coercion": "boolean_coercion_mutation_rejected",
    "checkpoint.identity_substitution": "checkpoint_substitution_rejected",
    "claim.admission_bypass": "claim_admission_bypass_rejected",
    "corpus.identity_substitution": "corpus_substitution_rejected",
    "dependency.identity_substitution": "dependency_substitution_rejected",
    "evaluator.exception_fail_open": "evaluator_exception_mutation_rejected",
    "exposure.gate_bypass": "exposure_gate_mutation_rejected",
    "field_key.mapping": "field_key_mapping_mutation_rejected",
    "grounding.completeness": "grounding_completeness_mutation_rejected",
    "grounding.denominator": "grounding_denominator_mutation_rejected",
    "grounding.evidence_shape": "grounding_evidence_shape_mutation_rejected",
    "grounding.scope": "grounding_scope_mutation_rejected",
    "population.duplicate": "duplicate_population_mutation_rejected",
    "population.extra": "extra_population_mutation_rejected",
    "population.missing": "missing_population_mutation_rejected",
    "retry.behavior": "retry_behavior_mutation_rejected",
    "runtime.identity_substitution": "runtime_substitution_rejected",
    "split.hash_bypass": "split_hash_mutation_rejected",
    "statistics.exclusions": "statistical_exclusion_mutation_rejected",
    "statistics.floor": "statistical_floor_mutation_rejected",
    "statistics.margin": "statistical_margin_mutation_rejected",
    "statistics.pairing_key": "statistical_pairing_mutation_rejected",
    "statistics.pooling": "statistical_pooling_mutation_rejected",
    "statistics.unit": "statistical_unit_mutation_rejected",
    "twin.no_refused_key": "no_refused_key_mutation_rejected",
    "twin.raw_output_safety": "twin_raw_output_mutation_rejected",
}

_SIGNATURE_REASONS = {
    _MUTATION_SIGNATURES[name]: reason for name, reason in _MUTATION_REASONS.items()
}

if _MUTATION_REASONS != MUTATION_EXPECTATIONS:  # pragma: no cover
    raise RuntimeError("mutation probe inventory differs from the canonical registry")
if tuple(sorted(_MUTATION_SIGNATURES)) != REQUIRED_MUTATIONS or len(_SIGNATURE_REASONS) != len(
    REQUIRED_MUTATIONS
):  # pragma: no cover
    raise RuntimeError("mutation probe bindings are missing, duplicated, or extra")
if (
    tuple(sorted(scenario_probe_input(name) and name for name in REQUIRED_SCENARIOS))
    != REQUIRED_SCENARIOS
):  # pragma: no cover
    raise RuntimeError("scenario probe inventory differs from the canonical registry")


__all__ = [
    "ProbeObservation",
    "mutation_probe_input",
    "run_mutation_probe",
    "run_scenario_probe",
    "scenario_probe_input",
]
