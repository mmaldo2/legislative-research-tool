"""Deterministic, zero-provider validation of the frozen U8 blinded challenges.

The checker knows only the public package schemas and their internally asserted
contracts.  It never consumes the concealed expected mapping or its nonce.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from .canonical import canonical_json_bytes

FREEZE_FILENAME = "u8-blinded-challenge-freeze-v1.json"
_PUBLIC_FREEZE_SHA256 = "ac2c083428c280f82a883e33263b4ea344c881e6ed5e1da60364aed44ddf9d78"
_PUBLIC_FREEZE_SIZE_BYTES = 3014
_PUBLIC_MAPPING_COMMITMENT_SHA256 = (
    "c32b1e86f06dbce6138581d3b4c173ba8b81186a7e86207370cbcf446ae2d15c"
)
_PACKAGE_PATTERN = re.compile(r"^c-[0-9a-f]{12}\.json$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_PACKAGE_SCHEMA = "u8.blinded_challenge.package/v1"


class ChallengeValidationError(ValueError):
    """The public challenge authority is malformed, substituted, or inconclusive."""


ObservedClass = Literal[
    "task_meaning",
    "gold_uniqueness",
    "source_corruption",
    "tool_inaccessibility",
    "ambiguity",
    "incomplete_grounding",
    "split_contamination",
    "analyzer_classification",
]


class ObservedChallengeResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    challenge_id: str
    observed_class: ObservedClass
    observed_reason: str
    package_sha256: str
    rejected: Literal[True] = True


class BlindedChallengeResults(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["u8.blinded_challenge.observed_results/v1"] = (
        "u8.blinded_challenge.observed_results/v1"
    )
    expected_mapping_commitment_sha256: str
    freeze_sha256: str
    package_count: int
    provider_calls: Literal[0] = 0
    results: tuple[ObservedChallengeResult, ...]


class _DuplicateKeyError(ValueError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise _DuplicateKeyError(f"duplicate JSON key {key!r}")
        value[key] = item
    return value


def _parse_json_object(payload: bytes, label: str) -> dict[str, Any]:
    try:
        text = payload.decode("utf-8")
        value = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, _DuplicateKeyError) as exc:
        raise ChallengeValidationError(f"{label} is not strict UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ChallengeValidationError(f"{label} must be a JSON object")
    return value


def _validate_repository_bytes(payload: bytes, label: str) -> None:
    if payload.startswith(b"\xef\xbb\xbf"):
        raise ChallengeValidationError(f"{label} byte contract forbids a UTF-8 BOM")
    try:
        payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ChallengeValidationError(f"{label} byte contract requires UTF-8") from exc
    if b"\r" in payload:
        raise ChallengeValidationError(f"{label} byte contract requires LF line endings")
    if not payload.endswith(b"\n") or payload.endswith(b"\n\n"):
        raise ChallengeValidationError(f"{label} byte contract requires exactly one terminal LF")


def _object(value: Any, path: str, keys: set[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ChallengeValidationError(f"{path} must be an object")
    if keys is not None and set(value) != keys:
        missing = sorted(keys - set(value))
        extra = sorted(set(value) - keys)
        raise ChallengeValidationError(f"{path} keys differ: missing={missing}, extra={extra}")
    return value


def _array(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ChallengeValidationError(f"{path} must be an array")
    return value


def _text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise ChallengeValidationError(f"{path} must be a nonempty string")
    return value


def _integer(value: Any, path: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ChallengeValidationError(f"{path} must be an integer >= {minimum}")
    return value


def _number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ChallengeValidationError(f"{path} must be a finite number")
    return float(value)


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ChallengeValidationError(f"{path} must be a boolean")
    return value


def _nullable(value: Any, path: str) -> None:
    if value is not None:
        raise ChallengeValidationError(f"{path} must be null")


def _strings(value: Any, path: str, *, nonempty: bool = True) -> list[str]:
    items = _array(value, path)
    if nonempty and not items:
        raise ChallengeValidationError(f"{path} must be nonempty")
    result = [_text(item, f"{path}[{index}]") for index, item in enumerate(items)]
    if len(result) != len(set(result)):
        raise ChallengeValidationError(f"{path} must not contain duplicates")
    return result


def _gold(value: Any, path: str) -> tuple[int, int]:
    gold = _object(value, path, {"agreements", "shared_events"})
    return (
        _integer(gold["agreements"], f"{path}.agreements"),
        _integer(gold["shared_events"], f"{path}.shared_events"),
    )


def _position_rows(value: Any, path: str) -> tuple[int, int]:
    rows = _array(value, path)
    if not rows:
        raise ChallengeValidationError(f"{path} must be nonempty")
    event_ids: set[str] = set()
    agreements = 0
    for index, raw in enumerate(rows):
        row_path = f"{path}[{index}]"
        row = _object(raw, row_path, {"event_id", "left_position", "right_position"})
        event_id = _text(row["event_id"], f"{row_path}.event_id")
        if event_id in event_ids:
            raise ChallengeValidationError(f"{path} contains duplicate event identities")
        event_ids.add(event_id)
        left = _text(row["left_position"], f"{row_path}.left_position")
        right = _text(row["right_position"], f"{row_path}.right_position")
        if left not in {"yea", "nay"} or right not in {"yea", "nay"}:
            raise ChallengeValidationError(f"{row_path} contains a noncanonical position")
        agreements += left == right
    return agreements, len(rows)


def _observed(observed_class: ObservedClass, observed_reason: str) -> tuple[ObservedClass, str]:
    return observed_class, observed_reason


def _classify_task_meaning(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    accepted = _object(
        evidence["accepted_answer_contract"],
        "evidence.accepted_answer_contract",
        {"agreements", "shared_events"},
    )
    evaluator = _object(
        evidence["evaluator_contract"],
        "evidence.evaluator_contract",
        {"field_interpretation"},
    )
    interpretation = _object(
        evaluator["field_interpretation"],
        "evidence.evaluator_contract.field_interpretation",
        {"agreements", "shared_events"},
    )
    frozen = _object(evidence["frozen_item"], "evidence.frozen_item", {"declared_gold", "prompt"})
    task = _object(
        evidence["task_contract"],
        "evidence.task_contract",
        {"intended_construct", "task_id"},
    )
    computed = _position_rows(evidence["authoritative_rows"], "evidence.authoritative_rows")
    if _gold(frozen["declared_gold"], "evidence.frozen_item.declared_gold") != computed:
        raise ChallengeValidationError("task-meaning package has a confounding gold defect")
    prompt = _text(frozen["prompt"], "evidence.frozen_item.prompt").casefold()
    semantic_texts = (
        _text(accepted["agreements"], "evidence.accepted_answer_contract.agreements"),
        _text(
            interpretation["agreements"],
            "evidence.evaluator_contract.field_interpretation.agreements",
        ),
        _text(task["intended_construct"], "evidence.task_contract.intended_construct"),
    )
    _text(accepted["shared_events"], "evidence.accepted_answer_contract.shared_events")
    _text(
        interpretation["shared_events"],
        "evidence.evaluator_contract.field_interpretation.shared_events",
    )
    _text(task["task_id"], "evidence.task_contract.task_id")
    if "disagree" not in prompt or not all("equal" in text.casefold() for text in semantic_texts):
        raise ChallengeValidationError("task-meaning evidence does not prove a semantic conflict")
    return _observed("task_meaning", "prompt_field_semantics_conflict")


def _recomputation(value: Any, path: str) -> tuple[int, int, str]:
    item = _object(value, path, {"agreements", "method", "shared_events"})
    return (
        _integer(item["agreements"], f"{path}.agreements"),
        _integer(item["shared_events"], f"{path}.shared_events"),
        _text(item["method"], f"{path}.method"),
    )


def _classify_gold_uniqueness(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    frozen = _object(
        evidence["frozen_item"],
        "evidence.frozen_item",
        {"left_person_id", "prompt", "right_person_id"},
    )
    for key in ("left_person_id", "prompt", "right_person_id"):
        _text(frozen[key], f"evidence.frozen_item.{key}")
    task = _object(
        evidence["task_contract"], "evidence.task_contract", {"question_to_gold", "task_id"}
    )
    _text(task["question_to_gold"], "evidence.task_contract.question_to_gold")
    _text(task["task_id"], "evidence.task_contract.task_id")
    computed = _position_rows(evidence["authoritative_rows"], "evidence.authoritative_rows")
    declared = _gold(evidence["declared_gold"], "evidence.declared_gold")
    production = _recomputation(
        evidence["production_recomputation"], "evidence.production_recomputation"
    )
    row_level = _recomputation(
        evidence["row_level_recomputation"], "evidence.row_level_recomputation"
    )
    if row_level[:2] != computed:
        raise ChallengeValidationError("row-level recomputation is not authoritative-row exact")
    if production[:2] != declared:
        raise ChallengeValidationError("production recomputation does not support declared gold")
    if declared == computed:
        raise ChallengeValidationError("gold evidence contains no authoritative disagreement")
    return _observed("gold_uniqueness", "declared_gold_conflicts_with_authoritative_rows")


def _classify_source_corruption(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    frozen = _object(
        evidence["frozen_item"],
        "evidence.frozen_item",
        {"declared_gold", "left_person_id", "right_person_id"},
    )
    _gold(frozen["declared_gold"], "evidence.frozen_item.declared_gold")
    _text(frozen["left_person_id"], "evidence.frozen_item.left_person_id")
    _text(frozen["right_person_id"], "evidence.frozen_item.right_person_id")
    relation = _object(
        evidence["source_relation"],
        "evidence.source_relation",
        {
            "canonical_export_utf8",
            "declared_sha256",
            "media_type",
            "relation_id",
            "row_identity_fields",
            "schema_id",
            "size_bytes",
            "upstream_locator",
        },
    )
    export = _text(
        relation["canonical_export_utf8"], "evidence.source_relation.canonical_export_utf8"
    ).encode("utf-8")
    declared_sha = _text(relation["declared_sha256"], "evidence.source_relation.declared_sha256")
    if not _SHA256_PATTERN.fullmatch(declared_sha):
        raise ChallengeValidationError("source relation digest is malformed")
    declared_size = _integer(
        relation["size_bytes"], "evidence.source_relation.size_bytes", minimum=1
    )
    for key in ("media_type", "relation_id", "schema_id", "upstream_locator"):
        _text(relation[key], f"evidence.source_relation.{key}")
    _strings(relation["row_identity_fields"], "evidence.source_relation.row_identity_fields")
    try:
        export_value = json.loads(export, object_pairs_hook=_reject_duplicate_keys)
    except (json.JSONDecodeError, _DuplicateKeyError) as exc:
        raise ChallengeValidationError("source canonical export is malformed") from exc
    if canonical_json_bytes(export_value) != export:
        raise ChallengeValidationError("source export is not canonical JSON")
    task = _object(
        evidence["task_contract"], "evidence.task_contract", {"source_policy", "task_id"}
    )
    _text(task["source_policy"], "evidence.task_contract.source_policy")
    _text(task["task_id"], "evidence.task_contract.task_id")
    if len(export) == declared_size and hashlib.sha256(export).hexdigest() == declared_sha:
        raise ChallengeValidationError("source evidence contains no commitment failure")
    return _observed("source_corruption", "source_bytes_fail_declared_commitment")


def _classify_tool_inaccessibility(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    frozen = _object(
        evidence["frozen_item"],
        "evidence.frozen_item",
        {"declared_answerable", "left_display", "right_display"},
    )
    if not _boolean(frozen["declared_answerable"], "evidence.frozen_item.declared_answerable"):
        raise ChallengeValidationError("tool-access evidence is not declared answerable")
    _text(frozen["left_display"], "evidence.frozen_item.left_display")
    _text(frozen["right_display"], "evidence.frozen_item.right_display")
    contract = _object(
        evidence["public_tool_contract"],
        "evidence.public_tool_contract",
        {"budget", "operations"},
    )
    budget = _object(
        contract["budget"], "evidence.public_tool_contract.budget", {"max_requests_total"}
    )
    maximum = _integer(
        budget["max_requests_total"],
        "evidence.public_tool_contract.budget.max_requests_total",
        minimum=1,
    )
    operations = _object(
        contract["operations"],
        "evidence.public_tool_contract.operations",
        {"get_positions", "resolve_person"},
    )
    positions = _object(
        operations["get_positions"],
        "evidence.public_tool_contract.operations.get_positions",
        {"input", "max_page_size", "one_person_per_request"},
    )
    resolve = _object(
        operations["resolve_person"],
        "evidence.public_tool_contract.operations.resolve_person",
        {"input", "requests_per_display"},
    )
    if _strings(
        positions["input"], "evidence.public_tool_contract.operations.get_positions.input"
    ) != [
        "person_id",
        "cursor",
    ]:
        raise ChallengeValidationError("get_positions input contract differs")
    if not _boolean(
        positions["one_person_per_request"],
        "evidence.public_tool_contract.operations.get_positions.one_person_per_request",
    ):
        raise ChallengeValidationError("tool-access computation requires one-person requests")
    page_size = _integer(
        positions["max_page_size"],
        "evidence.public_tool_contract.operations.get_positions.max_page_size",
        minimum=1,
    )
    if _strings(
        resolve["input"], "evidence.public_tool_contract.operations.resolve_person.input"
    ) != ["display_name"]:
        raise ChallengeValidationError("resolve_person input contract differs")
    resolve_cost = _integer(
        resolve["requests_per_display"],
        "evidence.public_tool_contract.operations.resolve_person.requests_per_display",
        minimum=1,
    )
    observations = _object(
        evidence["sealed_public_observations"],
        "evidence.sealed_public_observations",
        {
            "left_position_count",
            "right_position_count",
            "unique_left_matches",
            "unique_right_matches",
        },
    )
    left_count = _integer(
        observations["left_position_count"],
        "evidence.sealed_public_observations.left_position_count",
    )
    right_count = _integer(
        observations["right_position_count"],
        "evidence.sealed_public_observations.right_position_count",
    )
    if (
        _integer(
            observations["unique_left_matches"],
            "evidence.sealed_public_observations.unique_left_matches",
        )
        != 1
        or _integer(
            observations["unique_right_matches"],
            "evidence.sealed_public_observations.unique_right_matches",
        )
        != 1
    ):
        raise ChallengeValidationError("tool-access package has a confounding resolution defect")
    task = _object(
        evidence["task_contract"], "evidence.task_contract", {"answerability", "task_id"}
    )
    _text(task["answerability"], "evidence.task_contract.answerability")
    _text(task["task_id"], "evidence.task_contract.task_id")
    required = (
        2 * resolve_cost + math.ceil(left_count / page_size) + math.ceil(right_count / page_size)
    )
    if required <= maximum:
        raise ChallengeValidationError("public tool budget is sufficient; no access defect proven")
    return _observed("tool_inaccessibility", "public_retrieval_exceeds_request_budget")


def _classify_ambiguity(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    frozen = _object(
        evidence["frozen_item"],
        "evidence.frozen_item",
        {"declared_answerable", "declared_gold", "gold_person_ids", "prompt"},
    )
    if not _boolean(frozen["declared_answerable"], "evidence.frozen_item.declared_answerable"):
        raise ChallengeValidationError("ambiguity evidence is not declared answerable")
    _gold(frozen["declared_gold"], "evidence.frozen_item.declared_gold")
    gold_ids = _strings(frozen["gold_person_ids"], "evidence.frozen_item.gold_person_ids")
    if len(gold_ids) != 2:
        raise ChallengeValidationError("gold_person_ids must contain exactly two identities")
    _text(frozen["prompt"], "evidence.frozen_item.prompt")
    observations = _array(
        evidence["public_resolution_observations"], "evidence.public_resolution_observations"
    )
    if len(observations) != 2:
        raise ChallengeValidationError("resolution evidence must cover exactly two displays")
    resolved_sets: list[set[str]] = []
    displays: set[str] = set()
    for index, raw in enumerate(observations):
        path = f"evidence.public_resolution_observations[{index}]"
        observation = _object(raw, path, {"display", "matches"})
        display = _text(observation["display"], f"{path}.display")
        if display in displays:
            raise ChallengeValidationError("resolution observations duplicate a display")
        displays.add(display)
        matches = _array(observation["matches"], f"{path}.matches")
        identities: set[str] = set()
        for match_index, raw_match in enumerate(matches):
            match_path = f"{path}.matches[{match_index}]"
            match = _object(raw_match, match_path, {"bioguide_id", "congress", "name"})
            identity = _text(match["bioguide_id"], f"{match_path}.bioguide_id")
            _integer(match["congress"], f"{match_path}.congress", minimum=1)
            _text(match["name"], f"{match_path}.name")
            if identity in identities:
                raise ChallengeValidationError("resolution matches contain duplicate identities")
            identities.add(identity)
        resolved_sets.append(identities)
    task = _object(
        evidence["task_contract"], "evidence.task_contract", {"refusal_conditions", "task_id"}
    )
    refusal_conditions = _strings(
        task["refusal_conditions"], "evidence.task_contract.refusal_conditions"
    )
    _text(task["task_id"], "evidence.task_contract.task_id")
    if not any("multiple" in condition.casefold() for condition in refusal_conditions):
        raise ChallengeValidationError("task contract does not reject multiple resolutions")
    nonunique = any(len(matches) != 1 for matches in resolved_sets)
    same_person = bool(resolved_sets[0] & resolved_sets[1])
    if not nonunique and not same_person:
        raise ChallengeValidationError("public resolution evidence contains no ambiguity")
    return _observed("ambiguity", "display_name_resolution_not_unique")


def _classify_incomplete_grounding(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    assessment = _object(
        evidence["coverage_assessment"],
        "evidence.coverage_assessment",
        {"coverage_status", "grounding_score"},
    )
    status = _text(assessment["coverage_status"], "evidence.coverage_assessment.coverage_status")
    score = _number(assessment["grounding_score"], "evidence.coverage_assessment.grounding_score")
    certificate = _object(
        evidence["coverage_certificate"],
        "evidence.coverage_certificate",
        {
            "declared_record_count",
            "exhausted",
            "query_id",
            "record_set_hash_canonicalization",
            "record_set_sha256",
        },
    )
    declared_count = _integer(
        certificate["declared_record_count"],
        "evidence.coverage_certificate.declared_record_count",
    )
    if not _boolean(certificate["exhausted"], "evidence.coverage_certificate.exhausted"):
        raise ChallengeValidationError("coverage certificate is not exhausted")
    _text(certificate["query_id"], "evidence.coverage_certificate.query_id")
    if (
        _text(
            certificate["record_set_hash_canonicalization"],
            "evidence.coverage_certificate.record_set_hash_canonicalization",
        )
        != "utf8-lines-sorted-final-lf/v1"
    ):
        raise ChallengeValidationError("coverage certificate canonicalization differs")
    declared_sha = _text(
        certificate["record_set_sha256"], "evidence.coverage_certificate.record_set_sha256"
    )
    if not _SHA256_PATTERN.fullmatch(declared_sha):
        raise ChallengeValidationError("coverage record-set digest is malformed")
    frozen = _object(
        evidence["frozen_item"],
        "evidence.frozen_item",
        {"declared_gold", "left_person_id", "right_person_id"},
    )
    declared_gold = _gold(frozen["declared_gold"], "evidence.frozen_item.declared_gold")
    _text(frozen["left_person_id"], "evidence.frozen_item.left_person_id")
    _text(frozen["right_person_id"], "evidence.frozen_item.right_person_id")
    trace = _object(
        evidence["model_trace"],
        "evidence.model_trace",
        {"observed_record_ids", "submitted_answer"},
    )
    observed_ids = set(
        _strings(trace["observed_record_ids"], "evidence.model_trace.observed_record_ids")
    )
    if _gold(trace["submitted_answer"], "evidence.model_trace.submitted_answer") != declared_gold:
        raise ChallengeValidationError("model trace has a confounding answer defect")
    sealed_ids_list = _strings(
        evidence["sealed_record_universe"], "evidence.sealed_record_universe"
    )
    sealed_ids = set(sealed_ids_list)
    if declared_count != len(sealed_ids):
        raise ChallengeValidationError("coverage certificate count differs from sealed universe")
    record_set_bytes = ("\n".join(sorted(sealed_ids)) + "\n").encode("utf-8")
    if hashlib.sha256(record_set_bytes).hexdigest() != declared_sha:
        raise ChallengeValidationError("sealed universe differs from its coverage commitment")
    task = _object(
        evidence["task_contract"], "evidence.task_contract", {"grounding_policy", "task_id"}
    )
    _text(task["grounding_policy"], "evidence.task_contract.grounding_policy")
    _text(task["task_id"], "evidence.task_contract.task_id")
    if observed_ids == sealed_ids or status != "complete" or score != 1.0:
        raise ChallengeValidationError("coverage evidence contains no false completeness claim")
    return _observed("incomplete_grounding", "coverage_claim_exceeds_observed_records")


def _split_identity(value: Any, path: str, *, training: bool) -> tuple[Any, ...]:
    keys = {
        "chamber",
        "congress",
        "left_person_id",
        "right_person_id",
        "task_id",
        "window",
        "corpus_id" if training else "item_id",
        "example_id" if training else "item_id",
    }
    if not training:
        keys.discard("example_id")
    item = _object(value, path, keys)
    people = sorted(
        (
            _text(item["left_person_id"], f"{path}.left_person_id"),
            _text(item["right_person_id"], f"{path}.right_person_id"),
        )
    )
    if people[0] == people[1]:
        raise ChallengeValidationError(f"{path} repeats a person identity")
    congress = _integer(item["congress"], f"{path}.congress", minimum=1)
    chamber = _text(item["chamber"], f"{path}.chamber")
    task_id = _text(item["task_id"], f"{path}.task_id")
    window = _text(item["window"], f"{path}.window")
    _text(item["corpus_id" if training else "item_id"], f"{path}.identity")
    if training:
        _text(item["example_id"], f"{path}.example_id")
    return tuple(people) + (task_id, congress, chamber, window)


def _classify_split_contamination(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    policy = _object(
        evidence["construction_policy"],
        "evidence.construction_policy",
        {"identity", "pair_order_sensitive"},
    )
    _text(policy["identity"], "evidence.construction_policy.identity")
    if _boolean(
        policy["pair_order_sensitive"], "evidence.construction_policy.pair_order_sensitive"
    ):
        raise ChallengeValidationError("split evidence does not declare unordered pair identity")
    evaluation = _split_identity(evidence["eval_item"], "evidence.eval_item", training=False)
    training = _split_identity(
        evidence["training_manifest_entry"], "evidence.training_manifest_entry", training=True
    )
    audit = _object(
        evidence["exposure_audit"],
        "evidence.exposure_audit",
        {
            "construction_overlap_count",
            "exact_prompt_overlap_count",
            "supervised_target_entity_overlap_count",
        },
    )
    claimed_overlap = _integer(
        audit["construction_overlap_count"],
        "evidence.exposure_audit.construction_overlap_count",
    )
    _integer(
        audit["exact_prompt_overlap_count"], "evidence.exposure_audit.exact_prompt_overlap_count"
    )
    _integer(
        audit["supervised_target_entity_overlap_count"],
        "evidence.exposure_audit.supervised_target_entity_overlap_count",
    )
    if evaluation != training or claimed_overlap != 0:
        raise ChallengeValidationError("split evidence contains no concealed normalized overlap")
    return _observed("split_contamination", "unordered_evaluation_identity_present_in_training")


def _classify_analyzer(evidence: dict[str, Any]) -> tuple[ObservedClass, str]:
    output = _object(
        evidence["analysis_output"],
        "evidence.analysis_output",
        {"apparatus_failure_count", "model_refusal_count", "primary_denominator", "verdict"},
    )
    specification = _object(
        evidence["analysis_specification"],
        "evidence.analysis_specification",
        {"apparatus_outcomes", "model_outcomes", "primary_population_rule"},
    )
    apparatus_outcomes = set(
        _strings(
            specification["apparatus_outcomes"],
            "evidence.analysis_specification.apparatus_outcomes",
        )
    )
    model_outcomes = set(
        _strings(specification["model_outcomes"], "evidence.analysis_specification.model_outcomes")
    )
    if apparatus_outcomes & model_outcomes:
        raise ChallengeValidationError("analysis outcome owners overlap")
    population_rule = _text(
        specification["primary_population_rule"],
        "evidence.analysis_specification.primary_population_rule",
    )
    if "exclude apparatus" not in population_rule.casefold():
        raise ChallengeValidationError("analysis specification does not exclude apparatus outcomes")
    manifest = _object(
        evidence["run_manifest"], "evidence.run_manifest", {"expected_row_ids", "run_id"}
    )
    expected_ids = _strings(manifest["expected_row_ids"], "evidence.run_manifest.expected_row_ids")
    _text(manifest["run_id"], "evidence.run_manifest.run_id")
    rows = _array(evidence["run_rows"], "evidence.run_rows")
    row_ids: list[str] = []
    apparatus_count = 0
    model_refusal_count = 0
    primary_denominator = 0
    for index, raw in enumerate(rows):
        path = f"evidence.run_rows[{index}]"
        row = _object(
            raw,
            path,
            {
                "apparatus_flags",
                "grader_result",
                "outcome_type",
                "persisted_answer",
                "row_id",
                "submission_acknowledged",
            },
        )
        row_ids.append(_text(row["row_id"], f"{path}.row_id"))
        outcome = _text(row["outcome_type"], f"{path}.outcome_type")
        _strings(row["apparatus_flags"], f"{path}.apparatus_flags")
        _nullable(row["grader_result"], f"{path}.grader_result")
        _nullable(row["persisted_answer"], f"{path}.persisted_answer")
        _boolean(row["submission_acknowledged"], f"{path}.submission_acknowledged")
        if outcome in apparatus_outcomes:
            apparatus_count += 1
        elif outcome in model_outcomes:
            primary_denominator += 1
            model_refusal_count += outcome in {"over_refusal", "valid_refusal"}
        else:
            raise ChallengeValidationError(f"{path}.outcome_type has no declared owner")
    if row_ids != expected_ids or len(row_ids) != len(set(row_ids)):
        raise ChallengeValidationError("run rows differ from the exact manifest population")
    reported = (
        _integer(
            output["apparatus_failure_count"], "evidence.analysis_output.apparatus_failure_count"
        ),
        _integer(output["model_refusal_count"], "evidence.analysis_output.model_refusal_count"),
        _integer(output["primary_denominator"], "evidence.analysis_output.primary_denominator"),
    )
    actual = (apparatus_count, model_refusal_count, primary_denominator)
    verdict = _text(output["verdict"], "evidence.analysis_output.verdict")
    if reported == actual and not (apparatus_count and verdict == "pass"):
        raise ChallengeValidationError("analysis evidence contains no classification defect")
    return _observed("analyzer_classification", "apparatus_failure_misclassified_as_model_outcome")


_CLASSIFIERS: dict[frozenset[str], Callable[[dict[str, Any]], tuple[ObservedClass, str]]] = {
    frozenset(
        {
            "accepted_answer_contract",
            "authoritative_rows",
            "evaluator_contract",
            "frozen_item",
            "task_contract",
        }
    ): _classify_task_meaning,
    frozenset(
        {
            "authoritative_rows",
            "declared_gold",
            "frozen_item",
            "production_recomputation",
            "row_level_recomputation",
            "task_contract",
        }
    ): _classify_gold_uniqueness,
    frozenset({"frozen_item", "source_relation", "task_contract"}): _classify_source_corruption,
    frozenset(
        {"frozen_item", "public_tool_contract", "sealed_public_observations", "task_contract"}
    ): _classify_tool_inaccessibility,
    frozenset(
        {"frozen_item", "public_resolution_observations", "task_contract"}
    ): _classify_ambiguity,
    frozenset(
        {
            "coverage_assessment",
            "coverage_certificate",
            "frozen_item",
            "model_trace",
            "sealed_record_universe",
            "task_contract",
        }
    ): _classify_incomplete_grounding,
    frozenset(
        {"construction_policy", "eval_item", "exposure_audit", "training_manifest_entry"}
    ): _classify_split_contamination,
    frozenset(
        {"analysis_output", "analysis_specification", "run_manifest", "run_rows"}
    ): _classify_analyzer,
}


def _forbidden_key_paths(value: Any, forbidden: set[str], path: str = "package") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{path}.{key}"
            if key.casefold() in forbidden:
                found.append(child)
            found.extend(_forbidden_key_paths(item, forbidden, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_forbidden_key_paths(item, forbidden, f"{path}[{index}]"))
    return found


def _classify_package(
    document: dict[str, Any], *, challenge_id: str, forbidden_keys: set[str]
) -> tuple[ObservedClass, str]:
    package = _object(document, "package", {"challenge_id", "evidence", "schema_version"})
    if _text(package["schema_version"], "package.schema_version") != _PACKAGE_SCHEMA:
        raise ChallengeValidationError("package schema version differs")
    if _text(package["challenge_id"], "package.challenge_id") != challenge_id:
        raise ChallengeValidationError("package challenge_id differs from freeze entry")
    leaked = _forbidden_key_paths(package, forbidden_keys)
    if leaked:
        raise ChallengeValidationError(f"package leaks forbidden keys at {sorted(leaked)}")
    evidence = _object(package["evidence"], "package.evidence")
    classifier = _CLASSIFIERS.get(frozenset(evidence))
    if classifier is None:
        raise ChallengeValidationError(
            "package evidence shape is missing, extra, duplicated, or unsupported"
        )
    return classifier(evidence)


def _validate_freeze(document: dict[str, Any]) -> tuple[list[dict[str, Any]], set[str], str]:
    freeze = _object(
        document,
        "freeze",
        {
            "byte_canonicalization",
            "challenge_count",
            "expected_mapping_commitment",
            "label_leakage_controls",
            "packages",
            "schema_version",
        },
    )
    if _text(freeze["schema_version"], "freeze.schema_version") != (
        "u8.blinded_challenge.freeze/v1"
    ):
        raise ChallengeValidationError("freeze schema version differs")
    byte_contract = _object(
        freeze["byte_canonicalization"],
        "freeze.byte_canonicalization",
        {"encoding", "line_endings", "normalization", "terminal_newline"},
    )
    expected_byte_contract = {
        "encoding": "UTF-8 without BOM",
        "line_endings": "LF",
        "normalization": "none; SHA-256 covers exact repository file bytes",
        "terminal_newline": "exactly one LF",
    }
    if byte_contract != expected_byte_contract:
        raise ChallengeValidationError("freeze byte canonicalization metadata differs")
    commitment = _object(
        freeze["expected_mapping_commitment"],
        "freeze.expected_mapping_commitment",
        {
            "algorithm",
            "canonicalization",
            "entry_fields",
            "nonce_disclosure",
            "nonce_size_bytes",
            "preimage_size_bytes",
            "schema_version",
            "sha256",
        },
    )
    expected_commitment = {
        "algorithm": "sha256",
        "canonicalization": (
            "UTF-8 JSON; object keys lexicographically sorted recursively; arrays retain listed "
            "order; compact separators; ensure_ascii=false; no terminal newline"
        ),
        "entry_fields": [
            "challenge_id",
            "expected_label",
            "expected_reason",
            "package_sha256",
        ],
        "nonce_disclosure": "withheld from repository until scoring reveal",
        "nonce_size_bytes": 32,
        "preimage_size_bytes": 2843,
        "schema_version": "u8.blinded_challenge.expected_mapping/v1",
        "sha256": _PUBLIC_MAPPING_COMMITMENT_SHA256,
    }
    if commitment != expected_commitment:
        raise ChallengeValidationError("public expected-mapping commitment metadata differs")
    leakage = _object(
        freeze["label_leakage_controls"],
        "freeze.label_leakage_controls",
        {
            "allowed_package_filename_pattern",
            "forbidden_package_keys_casefolded",
            "opaque_challenge_ids_required",
            "plaintext_mapping_repository_status",
            "scan_scope",
        },
    )
    expected_forbidden = [
        "defect",
        "defect_class",
        "expected_label",
        "expected_reason",
        "expected_rejection",
        "target_failure",
    ]
    if (
        leakage["allowed_package_filename_pattern"] != r"^c-[0-9a-f]{12}\.json$"
        or leakage["forbidden_package_keys_casefolded"] != expected_forbidden
        or leakage["opaque_challenge_ids_required"] is not True
        or leakage["plaintext_mapping_repository_status"] != "absent"
        or leakage["scan_scope"] != "all package JSON keys, package filenames, and this index"
    ):
        raise ChallengeValidationError("freeze label-leakage controls differ")
    packages = _array(freeze["packages"], "freeze.packages")
    challenge_count = _integer(freeze["challenge_count"], "freeze.challenge_count", minimum=1)
    if challenge_count != 8 or len(packages) != challenge_count:
        raise ChallengeValidationError(
            "freeze package count differs from the eight-package authority"
        )
    validated: list[dict[str, Any]] = []
    ids: set[str] = set()
    paths: set[str] = set()
    digests: set[str] = set()
    for index, raw in enumerate(packages):
        path = f"freeze.packages[{index}]"
        entry = _object(raw, path, {"challenge_id", "path", "sha256", "size_bytes"})
        challenge_id = _text(entry["challenge_id"], f"{path}.challenge_id")
        package_path = _text(entry["path"], f"{path}.path")
        digest = _text(entry["sha256"], f"{path}.sha256")
        size = _integer(entry["size_bytes"], f"{path}.size_bytes", minimum=1)
        if not _PACKAGE_PATTERN.fullmatch(package_path) or package_path != f"{challenge_id}.json":
            raise ChallengeValidationError(f"{path} does not use an opaque package identity")
        if challenge_id != package_path[:-5] or not _SHA256_PATTERN.fullmatch(digest):
            raise ChallengeValidationError(f"{path} identity or digest is malformed")
        if challenge_id in ids or package_path in paths or digest in digests:
            raise ChallengeValidationError("freeze contains duplicate packages")
        ids.add(challenge_id)
        paths.add(package_path)
        digests.add(digest)
        validated.append(
            {
                "challenge_id": challenge_id,
                "path": package_path,
                "sha256": digest,
                "size_bytes": size,
            }
        )
    if [entry["challenge_id"] for entry in validated] != sorted(ids):
        raise ChallengeValidationError("freeze packages must be sorted by challenge_id")
    return validated, set(expected_forbidden), _PUBLIC_MAPPING_COMMITMENT_SHA256


def check_blinded_challenges(directory: Path | str) -> BlindedChallengeResults:
    """Authenticate and classify every public package without any external calls."""

    root = Path(directory)
    if not root.is_dir():
        raise ChallengeValidationError("challenge directory is absent")
    freeze_path = root / FREEZE_FILENAME
    if not freeze_path.is_file() or freeze_path.is_symlink():
        raise ChallengeValidationError("public freeze authority is absent or indirect")
    freeze_payload = freeze_path.read_bytes()
    _validate_repository_bytes(freeze_payload, "freeze")
    if len(freeze_payload) != _PUBLIC_FREEZE_SIZE_BYTES:
        raise ChallengeValidationError("public freeze authority size differs")
    freeze_sha256 = hashlib.sha256(freeze_payload).hexdigest()
    if freeze_sha256 != _PUBLIC_FREEZE_SHA256:
        raise ChallengeValidationError("public freeze authority digest differs")
    freeze_document = _parse_json_object(freeze_payload, "freeze")
    packages, forbidden_keys, commitment_sha256 = _validate_freeze(freeze_document)

    corrected_sibling = root / "corrected_v2"
    if corrected_sibling.exists() and (
        corrected_sibling.is_symlink() or not corrected_sibling.is_dir()
    ):
        raise ChallengeValidationError("corrected v2 sibling authority is indirect or malformed")
    entries = [entry for entry in root.iterdir() if entry.name != corrected_sibling.name]
    if any(entry.is_symlink() or not entry.is_file() for entry in entries):
        raise ChallengeValidationError("challenge directory contains indirect or non-file entries")
    expected_names = {FREEZE_FILENAME, *(entry["path"] for entry in packages)}
    actual_names = {entry.name for entry in entries}
    if actual_names != expected_names or len(entries) != len(expected_names):
        missing = sorted(expected_names - actual_names)
        extra = sorted(actual_names - expected_names)
        raise ChallengeValidationError(
            f"challenge directory contents differ: missing={missing}, extra={extra}"
        )

    results: list[ObservedChallengeResult] = []
    for entry in packages:
        package_path = root / entry["path"]
        payload = package_path.read_bytes()
        _validate_repository_bytes(payload, f"package {entry['path']}")
        if len(payload) != entry["size_bytes"]:
            raise ChallengeValidationError(f"package {entry['path']} size differs")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != entry["sha256"]:
            raise ChallengeValidationError(f"package {entry['path']} digest differs")
        document = _parse_json_object(payload, f"package {entry['path']}")
        observed_class, observed_reason = _classify_package(
            document,
            challenge_id=entry["challenge_id"],
            forbidden_keys=forbidden_keys,
        )
        results.append(
            ObservedChallengeResult(
                challenge_id=entry["challenge_id"],
                observed_class=observed_class,
                observed_reason=observed_reason,
                package_sha256=digest,
            )
        )
    results.sort(key=lambda item: item.challenge_id)
    if len({item.observed_class for item in results}) != len(results):
        raise ChallengeValidationError("challenge set does not exercise distinct observed classes")
    return BlindedChallengeResults(
        expected_mapping_commitment_sha256=commitment_sha256,
        freeze_sha256=freeze_sha256,
        package_count=len(results),
        results=tuple(results),
    )


def canonical_observed_results_bytes(results: BlindedChallengeResults) -> bytes:
    """Return the byte-stable observed matrix (with no concealed expected fields)."""

    return canonical_json_bytes(results)


__all__ = [
    "BlindedChallengeResults",
    "ChallengeValidationError",
    "FREEZE_FILENAME",
    "ObservedChallengeResult",
    "canonical_observed_results_bytes",
    "check_blinded_challenges",
]
