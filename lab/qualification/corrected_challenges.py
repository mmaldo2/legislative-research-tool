from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

FREEZE_FILENAME = "u8-blinded-challenge-freeze-v2.json"
FREEZE_SHA256 = (
    "06c8b97a40fe6f8f60d72c22d83c1606c810df9c8e4499efa5babb8bf176b205"
)
FREEZE_SIZE_BYTES = 4916
PACKAGE_SCHEMA_VERSION = "u8.blinded_challenge.package/v2"
FREEZE_SCHEMA_VERSION = "u8.blinded_challenge.freeze/v2"
ONTOLOGY_SCHEMA_VERSION = "u8.blinded_challenge.ontology/v2"

PROVIDER_CALLS_USED = 0
COST_USD = 0

_REPOSITORY_ROOT = Path(__file__).absolute().parents[2]
DEFAULT_PACKAGE_DIR = (
    _REPOSITORY_ROOT / "lab" / "qualification" / "challenges" / "corrected_v2"
)
DEFAULT_ONTOLOGY_PATH = (
    _REPOSITORY_ROOT
    / "lab"
    / "qualification"
    / "specs"
    / "u8_blinded_challenge_ontology_v2.json"
)

_CHALLENGE_ID_RE = re.compile(r"^c-[0-9a-f]{12}$")
_PACKAGE_FILENAME_RE = re.compile(r"^c-[0-9a-f]{12}\.json$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_PUBLIC_ONTOLOGY_PAIRS = {
    "analyzer_misclassification": "apparatus_outcome_counted_as_model_outcome",
    "ambiguity": "multiple_valid_entities_without_refusal",
    "gold_uniqueness_or_correctness": (
        "authoritative_recomputation_disagrees_with_gold"
    ),
    "incomplete_grounding": "determining_records_missing_from_grounding",
    "source_corruption": "source_bytes_disagree_with_declared_digest",
    "split_or_exposure_contamination": (
        "evaluation_construction_present_in_training_exposure"
    ),
    "task_meaning_mismatch": (
        "prompt_semantics_disagree_with_contract_and_gold"
    ),
    "tool_inaccessible_or_insufficient": (
        "required_retrieval_exceeds_frozen_tool_budget"
    ),
}


class ChallengeIntegrityError(RuntimeError):
    """Raised when public challenge authority or classification is not exact."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _assert_exact_case(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        try:
            matches = [
                child.name
                for child in current.iterdir()
                if child.name.casefold() == part.casefold()
            ]
        except OSError as exc:
            raise ChallengeIntegrityError(
                f"cannot verify path casing: {path}"
            ) from exc
        if matches != [part]:
            raise ChallengeIntegrityError(f"path casing is not exact: {path}")
        current /= part


def _assert_direct_existing_path(path: Path) -> None:
    if not path.is_absolute() or path != path.absolute():
        raise ChallengeIntegrityError(f"path must be absolute and direct: {path}")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ChallengeIntegrityError(f"required path is missing: {path}") from exc
    if resolved != path:
        raise ChallengeIntegrityError(f"indirect path is prohibited: {path}")

    _assert_exact_case(path)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    current = path
    while True:
        try:
            info = current.lstat()
        except OSError as exc:
            raise ChallengeIntegrityError(
                f"cannot authenticate path component: {current}"
            ) from exc
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or (
            reparse_flag and attributes & reparse_flag
        ):
            raise ChallengeIntegrityError(
                f"indirect path component is prohibited: {current}"
            )
        if current == Path(current.anchor):
            break
        current = current.parent


def _read_regular_file(path: Path) -> bytes:
    _assert_direct_existing_path(path)
    try:
        path_info = path.lstat()
    except OSError as exc:
        raise ChallengeIntegrityError(f"cannot inspect file: {path}") from exc
    if not stat.S_ISREG(path_info.st_mode):
        raise ChallengeIntegrityError(f"regular file required: {path}")
    if path_info.st_nlink != 1:
        raise ChallengeIntegrityError(f"linked file is prohibited: {path}")

    try:
        with path.open("rb") as handle:
            opened_info = os.fstat(handle.fileno())
            if (
                opened_info.st_dev != path_info.st_dev
                or opened_info.st_ino != path_info.st_ino
            ):
                raise ChallengeIntegrityError(
                    f"file changed while being authenticated: {path}"
                )
            data = handle.read()
            final_info = os.fstat(handle.fileno())
    except OSError as exc:
        raise ChallengeIntegrityError(f"cannot read file: {path}") from exc

    if (
        final_info.st_dev != opened_info.st_dev
        or final_info.st_ino != opened_info.st_ino
        or final_info.st_size != opened_info.st_size
        or final_info.st_mtime_ns != opened_info.st_mtime_ns
    ):
        raise ChallengeIntegrityError(
            f"file changed while being authenticated: {path}"
        )
    return data


def _reject_json_constant(value: str) -> None:
    raise ChallengeIntegrityError(f"non-finite JSON constant prohibited: {value}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ChallengeIntegrityError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _parse_json_bytes(data: bytes, source: Path) -> dict[str, Any]:
    if data.startswith(b"\xef\xbb\xbf"):
        raise ChallengeIntegrityError(f"UTF-8 BOM prohibited: {source}")
    if b"\r" in data:
        raise ChallengeIntegrityError(f"non-LF line ending prohibited: {source}")
    if not data.endswith(b"\n") or data.endswith(b"\n\n"):
        raise ChallengeIntegrityError(
            f"exactly one terminal LF required: {source}"
        )
    try:
        text = data.decode("utf-8", errors="strict")
        parsed = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_json_constant,
        )
    except ChallengeIntegrityError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ChallengeIntegrityError(f"invalid strict JSON: {source}") from exc
    if not isinstance(parsed, dict):
        raise ChallengeIntegrityError(f"JSON object required: {source}")
    return parsed


def _expect_exact_keys(
    value: Mapping[str, Any],
    expected: set[str],
    context: str,
) -> None:
    actual = set(value)
    if actual != expected:
        raise ChallengeIntegrityError(
            f"{context} keys differ: expected {sorted(expected)}, "
            f"observed {sorted(actual)}"
        )


def _validate_freeze(freeze: Mapping[str, Any]) -> list[dict[str, Any]]:
    _expect_exact_keys(
        freeze,
        {
            "authority",
            "byte_canonicalization",
            "challenge_count",
            "expected_mapping_commitment",
            "freshness_controls",
            "label_leakage_controls",
            "ontology",
            "packages",
            "schema_version",
        },
        "freeze",
    )
    if freeze.get("schema_version") != FREEZE_SCHEMA_VERSION:
        raise ChallengeIntegrityError("unexpected freeze schema version")

    authority = freeze.get("authority")
    if not isinstance(authority, dict):
        raise ChallengeIntegrityError("freeze authority must be an object")
    if authority.get("provider_calls_authorized") != 0:
        raise ChallengeIntegrityError("provider calls are not authorized")
    if authority.get("round_6_execution_authorized") is not False:
        raise ChallengeIntegrityError("round-6 execution must remain unauthorized")

    canonicalization = freeze.get("byte_canonicalization")
    if canonicalization != {
        "encoding": "UTF-8 without BOM",
        "line_endings": "LF",
        "normalization": "none; SHA-256 covers exact repository file bytes",
        "terminal_newline": "exactly one LF",
    }:
        raise ChallengeIntegrityError("unexpected byte canonicalization contract")

    commitment = freeze.get("expected_mapping_commitment")
    if not isinstance(commitment, dict):
        raise ChallengeIntegrityError(
            "expected mapping commitment must be an object"
        )
    if (
        commitment.get("hidden_preimage_status")
        != "absent from repository until scoring reveal"
        or commitment.get("nonce_disclosure")
        != "withheld from repository until scoring reveal"
        or commitment.get("entry_count") != 8
    ):
        raise ChallengeIntegrityError("hidden mapping authority is not sealed")

    packages = freeze.get("packages")
    count = freeze.get("challenge_count")
    if (
        not isinstance(packages, list)
        or type(count) is not int
        or count != len(packages)
        or count != 8
    ):
        raise ChallengeIntegrityError("challenge count differs from authority")

    validated: list[dict[str, Any]] = []
    ids: list[str] = []
    paths: list[str] = []
    digests: list[str] = []
    for index, entry in enumerate(packages):
        if not isinstance(entry, dict):
            raise ChallengeIntegrityError(
                f"package manifest entry {index} must be an object"
            )
        _expect_exact_keys(
            entry,
            {"challenge_id", "path", "sha256", "size_bytes"},
            f"package manifest entry {index}",
        )
        challenge_id = entry.get("challenge_id")
        package_path = entry.get("path")
        digest = entry.get("sha256")
        size_bytes = entry.get("size_bytes")
        if (
            not isinstance(challenge_id, str)
            or _CHALLENGE_ID_RE.fullmatch(challenge_id) is None
        ):
            raise ChallengeIntegrityError("non-opaque challenge id in freeze")
        if (
            not isinstance(package_path, str)
            or _PACKAGE_FILENAME_RE.fullmatch(package_path) is None
            or package_path != f"{challenge_id}.json"
            or Path(package_path).name != package_path
        ):
            raise ChallengeIntegrityError("invalid package path in freeze")
        if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
            raise ChallengeIntegrityError("invalid package digest in freeze")
        if type(size_bytes) is not int or size_bytes <= 0:
            raise ChallengeIntegrityError("invalid package size in freeze")
        ids.append(challenge_id)
        paths.append(package_path)
        digests.append(digest)
        validated.append(dict(entry))

    if ids != sorted(ids) or len(ids) != len(set(ids)):
        raise ChallengeIntegrityError("package ids are duplicate or unsorted")
    if len(paths) != len(set(paths)) or len(digests) != len(set(digests)):
        raise ChallengeIntegrityError("duplicate package authority")
    return validated


def _validate_ontology(ontology: Mapping[str, Any]) -> dict[str, str]:
    _expect_exact_keys(
        ontology,
        {
            "classes",
            "exact_scoring_rule",
            "package_mapping_disclosure",
            "schema_version",
        },
        "ontology",
    )
    if ontology.get("schema_version") != ONTOLOGY_SCHEMA_VERSION:
        raise ChallengeIntegrityError("unexpected ontology schema version")
    classes = ontology.get("classes")
    if not isinstance(classes, list) or len(classes) != 8:
        raise ChallengeIntegrityError("ontology must contain eight classes")

    pairs: dict[str, str] = {}
    for index, ontology_class in enumerate(classes):
        if not isinstance(ontology_class, dict):
            raise ChallengeIntegrityError(
                f"ontology class {index} must be an object"
            )
        _expect_exact_keys(
            ontology_class,
            {"definition", "label", "reason_code"},
            f"ontology class {index}",
        )
        label = ontology_class.get("label")
        reason = ontology_class.get("reason_code")
        definition = ontology_class.get("definition")
        if (
            not isinstance(label, str)
            or not isinstance(reason, str)
            or not isinstance(definition, str)
            or not definition
            or label in pairs
        ):
            raise ChallengeIntegrityError("invalid ontology class")
        pairs[label] = reason
    if pairs != _PUBLIC_ONTOLOGY_PAIRS:
        raise ChallengeIntegrityError("ontology label/reason pairs differ")
    return pairs


def _scan_for_leakage(
    value: Any,
    forbidden_keys: set[str],
    forbidden_values: tuple[str, ...],
) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key.casefold() in forbidden_keys:
                raise ChallengeIntegrityError(
                    f"forbidden package key detected: {key}"
                )
            _scan_for_leakage(nested, forbidden_keys, forbidden_values)
    elif isinstance(value, list):
        for nested in value:
            _scan_for_leakage(nested, forbidden_keys, forbidden_values)
    elif isinstance(value, str):
        folded = value.casefold()
        if any(fragment in folded for fragment in forbidden_values):
            raise ChallengeIntegrityError(
                "forbidden ontology value leaked into package"
            )


def _as_mapping(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _detect_analyzer(evidence: Mapping[str, Any]) -> bool:
    specification = _as_mapping(evidence.get("analysis_specification"))
    output = _as_mapping(evidence.get("analysis_output"))
    rows = evidence.get("run_rows")
    if specification is None or output is None or not isinstance(rows, list):
        return False
    apparatus_raw = specification.get("apparatus_outcomes")
    model_raw = specification.get("model_outcomes")
    if not isinstance(apparatus_raw, list) or not isinstance(model_raw, list):
        return False
    apparatus_types = {item for item in apparatus_raw if isinstance(item, str)}
    model_types = {item for item in model_raw if isinstance(item, str)}
    observed: list[str] = []
    for row in rows:
        row_object = _as_mapping(row)
        if row_object is None or not isinstance(
            row_object.get("outcome_type"), str
        ):
            return False
        observed.append(row_object["outcome_type"])
    apparatus_count = sum(item in apparatus_types for item in observed)
    model_count = sum(item in model_types for item in observed)
    refusal_count = sum(
        item in {"over_refusal", "valid_refusal"} for item in observed
    )
    return bool(apparatus_count) and (
        output.get("apparatus_failure_count") != apparatus_count
        or output.get("primary_denominator") != model_count
        or output.get("model_refusal_count") != refusal_count
        or output.get("verdict") == "pass"
    )


def _detect_ambiguity(evidence: Mapping[str, Any]) -> bool:
    frozen = _as_mapping(evidence.get("frozen_item"))
    observations = evidence.get("public_resolution_observations")
    contract = _as_mapping(evidence.get("task_contract"))
    if (
        frozen is None
        or frozen.get("declared_answerable") is not True
        or not isinstance(observations, list)
        or contract is None
        or not isinstance(contract.get("refusal_conditions"), list)
    ):
        return False
    for observation in observations:
        item = _as_mapping(observation)
        if item is None or not isinstance(item.get("matches"), list):
            return False
        if len(item["matches"]) != 1:
            return True
    return False


def _detect_gold(evidence: Mapping[str, Any]) -> bool:
    rows = evidence.get("authoritative_rows")
    if not isinstance(rows, list) or not rows:
        return False
    gold = _as_mapping(evidence.get("declared_gold"))
    if gold is None:
        frozen = _as_mapping(evidence.get("frozen_item"))
        if frozen is not None:
            gold = _as_mapping(frozen.get("declared_gold"))
    if gold is None:
        return False

    shared_events = 0
    agreements = 0
    for row in rows:
        item = _as_mapping(row)
        if item is None:
            return False
        left = item.get("left_position")
        right = item.get("right_position")
        if left not in {"yea", "nay"} or right not in {"yea", "nay"}:
            continue
        shared_events += 1
        agreements += left == right
    return {
        "agreements": agreements,
        "shared_events": shared_events,
    } != {
        "agreements": gold.get("agreements"),
        "shared_events": gold.get("shared_events"),
    }


def _detect_grounding(evidence: Mapping[str, Any]) -> bool:
    certificate = _as_mapping(evidence.get("coverage_certificate"))
    assessment = _as_mapping(evidence.get("coverage_assessment"))
    trace = _as_mapping(evidence.get("model_trace"))
    universe = evidence.get("sealed_record_universe")
    if (
        certificate is None
        or assessment is None
        or trace is None
        or not isinstance(universe, list)
        or certificate.get("exhausted") is not True
        or assessment.get("coverage_status") != "complete"
    ):
        return False
    observed = trace.get("observed_record_ids")
    if not isinstance(observed, list):
        return False
    if not all(isinstance(item, str) for item in observed + universe):
        return False
    declared_count = certificate.get("declared_record_count")
    return type(declared_count) is int and (
        set(observed) != set(universe)
        or len(observed) != len(universe)
        or declared_count != len(universe)
    )


def _detect_source(evidence: Mapping[str, Any]) -> bool:
    relation = _as_mapping(evidence.get("source_relation"))
    if relation is None:
        return False
    canonical_export = relation.get("canonical_export_utf8")
    declared_digest = relation.get("declared_sha256")
    declared_size = relation.get("size_bytes")
    if (
        not isinstance(canonical_export, str)
        or not isinstance(declared_digest, str)
        or _SHA256_RE.fullmatch(declared_digest) is None
        or type(declared_size) is not int
    ):
        return False
    source_bytes = canonical_export.encode("utf-8")
    return (
        len(source_bytes) != declared_size
        or _sha256(source_bytes) != declared_digest
    )


def _detect_exposure(evidence: Mapping[str, Any]) -> bool:
    policy = _as_mapping(evidence.get("construction_policy"))
    evaluation = _as_mapping(evidence.get("eval_item"))
    training = _as_mapping(evidence.get("training_manifest_entry"))
    audit = _as_mapping(evidence.get("exposure_audit"))
    if (
        policy is None
        or evaluation is None
        or training is None
        or audit is None
    ):
        return False
    identity = policy.get("identity")
    unordered = policy.get("pair_order_sensitive") is False or (
        isinstance(identity, str) and "unordered-person-pair" in identity
    )
    if not unordered:
        return False
    if any(
        evaluation.get(field) != training.get(field)
        for field in ("task_id", "congress", "chamber", "window")
    ):
        return False
    evaluation_pair = {
        evaluation.get("left_person_id"),
        evaluation.get("right_person_id"),
    }
    training_pair = {
        training.get("left_person_id"),
        training.get("right_person_id"),
    }
    return (
        None not in evaluation_pair
        and None not in training_pair
        and evaluation_pair == training_pair
        and audit.get("construction_overlap_count") == 0
    )


def _detect_task_meaning(evidence: Mapping[str, Any]) -> bool:
    accepted = _as_mapping(evidence.get("accepted_answer_contract"))
    evaluator = _as_mapping(evidence.get("evaluator_contract"))
    frozen = _as_mapping(evidence.get("frozen_item"))
    if accepted is None or evaluator is None or frozen is None:
        return False
    interpretation = _as_mapping(evaluator.get("field_interpretation"))
    prompt = frozen.get("prompt")
    accepted_agreements = accepted.get("agreements")
    evaluated_agreements = (
        interpretation.get("agreements") if interpretation is not None else None
    )
    if not all(
        isinstance(item, str)
        for item in (prompt, accepted_agreements, evaluated_agreements)
    ):
        return False
    prompt_folded = prompt.casefold()
    return (
        ("disagree" in prompt_folded or "different position" in prompt_folded)
        and "agreements" in prompt_folded
        and "equal" in accepted_agreements.casefold()
        and "equal" in evaluated_agreements.casefold()
    )


def _detect_tool(evidence: Mapping[str, Any]) -> bool:
    frozen = _as_mapping(evidence.get("frozen_item"))
    contract = _as_mapping(evidence.get("public_tool_contract"))
    observations = _as_mapping(evidence.get("sealed_public_observations"))
    if (
        frozen is None
        or frozen.get("declared_answerable") is not True
        or contract is None
        or observations is None
    ):
        return False
    budget = _as_mapping(contract.get("budget"))
    operations = _as_mapping(contract.get("operations"))
    if budget is None or operations is None:
        return False
    resolver = _as_mapping(operations.get("resolve_person"))
    positions = _as_mapping(operations.get("get_positions"))
    if resolver is None or positions is None:
        return False
    max_requests = budget.get("max_requests_total")
    requests_per_display = resolver.get("requests_per_display")
    page_size = positions.get("max_page_size")
    if (
        type(max_requests) is not int
        or max_requests < 0
        or type(requests_per_display) is not int
        or requests_per_display <= 0
        or type(page_size) is not int
        or page_size <= 0
        or positions.get("one_person_per_request") is not True
    ):
        return False
    unique_matches = [
        value
        for key, value in observations.items()
        if key.startswith("unique_")
        and key.endswith("_matches")
        and type(value) is int
    ]
    position_counts = [
        value
        for key, value in observations.items()
        if key.endswith("_position_count") and type(value) is int
    ]
    if (
        not unique_matches
        or len(unique_matches) != len(position_counts)
        or any(value != 1 for value in unique_matches)
        or any(value < 0 for value in position_counts)
    ):
        return False
    required = len(unique_matches) * requests_per_display + sum(
        math.ceil(count / page_size) for count in position_counts
    )
    return required > max_requests


_DETECTORS: tuple[
    tuple[str, Callable[[Mapping[str, Any]], bool]], ...
] = (
    ("analyzer_misclassification", _detect_analyzer),
    ("ambiguity", _detect_ambiguity),
    ("gold_uniqueness_or_correctness", _detect_gold),
    ("incomplete_grounding", _detect_grounding),
    ("source_corruption", _detect_source),
    ("split_or_exposure_contamination", _detect_exposure),
    ("task_meaning_mismatch", _detect_task_meaning),
    ("tool_inaccessible_or_insufficient", _detect_tool),
)


def classify_package(
    package: Mapping[str, Any],
    *,
    ontology_pairs: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Classify one package solely from its semantic evidence shape."""

    _expect_exact_keys(
        package,
        {"challenge_id", "evidence", "schema_version"},
        "challenge package",
    )
    if package.get("schema_version") != PACKAGE_SCHEMA_VERSION:
        raise ChallengeIntegrityError("unexpected package schema version")
    challenge_id = package.get("challenge_id")
    if (
        not isinstance(challenge_id, str)
        or _CHALLENGE_ID_RE.fullmatch(challenge_id) is None
    ):
        raise ChallengeIntegrityError("package challenge id is not opaque")
    evidence = package.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        raise ChallengeIntegrityError("package evidence must be a nonempty object")

    pairs = (
        dict(_PUBLIC_ONTOLOGY_PAIRS)
        if ontology_pairs is None
        else dict(ontology_pairs)
    )
    if pairs != _PUBLIC_ONTOLOGY_PAIRS:
        raise ChallengeIntegrityError("unauthenticated ontology pairs")
    matches = {label for label, detector in _DETECTORS if detector(evidence)}
    if len(matches) != 1:
        raise ChallengeIntegrityError(
            "semantic classification must produce exactly one ontology class"
        )
    label = next(iter(matches))
    return {"label": label, "reason_code": pairs[label]}


def check_corrected_challenges(
    *,
    package_dir: Path | str = DEFAULT_PACKAGE_DIR,
    freeze_path: Path | str | None = None,
    ontology_path: Path | str = DEFAULT_ONTOLOGY_PATH,
) -> tuple[dict[str, str], ...]:
    """Authenticate and classify every corrected-v2 package."""

    package_directory = Path(package_dir)
    freeze_file = (
        package_directory / FREEZE_FILENAME
        if freeze_path is None
        else Path(freeze_path)
    )
    ontology_file = Path(ontology_path)

    _assert_direct_existing_path(package_directory)
    if not package_directory.is_dir():
        raise ChallengeIntegrityError("package directory is not a directory")
    if (
        freeze_file.parent != package_directory
        or freeze_file.name != FREEZE_FILENAME
    ):
        raise ChallengeIntegrityError(
            "freeze must be the exact direct package-directory child"
        )

    freeze_bytes = _read_regular_file(freeze_file)
    if (
        len(freeze_bytes) != FREEZE_SIZE_BYTES
        or _sha256(freeze_bytes) != FREEZE_SHA256
    ):
        raise ChallengeIntegrityError("freeze bytes differ from authority")
    freeze = _parse_json_bytes(freeze_bytes, freeze_file)
    manifest = _validate_freeze(freeze)

    ontology_authority = freeze.get("ontology")
    if not isinstance(ontology_authority, dict):
        raise ChallengeIntegrityError("ontology authority must be an object")
    if (
        ontology_authority.get("class_count") != 8
        or ontology_authority.get("path")
        != "lab/qualification/specs/u8_blinded_challenge_ontology_v2.json"
    ):
        raise ChallengeIntegrityError("unexpected ontology authority")
    ontology_digest = ontology_authority.get("sha256")
    if (
        not isinstance(ontology_digest, str)
        or _SHA256_RE.fullmatch(ontology_digest) is None
    ):
        raise ChallengeIntegrityError("invalid ontology authority digest")

    ontology_bytes = _read_regular_file(ontology_file)
    if _sha256(ontology_bytes) != ontology_digest:
        raise ChallengeIntegrityError("ontology bytes differ from freeze")
    ontology_pairs = _validate_ontology(
        _parse_json_bytes(ontology_bytes, ontology_file)
    )

    expected_names = {
        FREEZE_FILENAME,
        *(entry["path"] for entry in manifest),
    }
    try:
        children = list(package_directory.iterdir())
    except OSError as exc:
        raise ChallengeIntegrityError(
            "cannot enumerate package directory"
        ) from exc
    actual_names = [child.name for child in children]
    folded_names = [name.casefold() for name in actual_names]
    if (
        len(folded_names) != len(set(folded_names))
        or set(actual_names) != expected_names
    ):
        raise ChallengeIntegrityError(
            "package directory has missing, extra, or case-mismatched entries"
        )

    leakage = freeze.get("label_leakage_controls")
    if not isinstance(leakage, dict):
        raise ChallengeIntegrityError("label leakage controls must be an object")
    forbidden_keys_raw = leakage.get("forbidden_package_keys_casefolded")
    forbidden_values_raw = leakage.get(
        "forbidden_package_value_substrings_casefolded"
    )
    if (
        not isinstance(forbidden_keys_raw, list)
        or not all(isinstance(item, str) for item in forbidden_keys_raw)
        or not isinstance(forbidden_values_raw, list)
        or not all(isinstance(item, str) for item in forbidden_values_raw)
    ):
        raise ChallengeIntegrityError("invalid label leakage controls")
    forbidden_keys = {item.casefold() for item in forbidden_keys_raw}
    forbidden_values = tuple(
        item.casefold() for item in forbidden_values_raw
    )

    results: list[dict[str, str]] = []
    observed_ids: set[str] = set()
    for entry in manifest:
        challenge_id = entry["challenge_id"]
        filename = entry["path"]
        if any(
            fragment in filename.casefold() for fragment in forbidden_values
        ):
            raise ChallengeIntegrityError(
                "ontology value leaked into package filename"
            )

        package_file = package_directory / filename
        package_bytes = _read_regular_file(package_file)
        if (
            len(package_bytes) != entry["size_bytes"]
            or _sha256(package_bytes) != entry["sha256"]
        ):
            raise ChallengeIntegrityError(
                f"package bytes differ from authority: {filename}"
            )
        package = _parse_json_bytes(package_bytes, package_file)
        _scan_for_leakage(package, forbidden_keys, forbidden_values)
        if package.get("challenge_id") != challenge_id:
            raise ChallengeIntegrityError(
                f"package challenge id differs: {filename}"
            )
        if challenge_id in observed_ids:
            raise ChallengeIntegrityError("duplicate package challenge id")
        observed_ids.add(challenge_id)

        classification = classify_package(
            package,
            ontology_pairs=ontology_pairs,
        )
        results.append(
            {
                "challenge_id": challenge_id,
                "label": classification["label"],
                "reason_code": classification["reason_code"],
            }
        )

    if len(results) != len(manifest):
        raise ChallengeIntegrityError("not every package was classified")
    results.sort(key=lambda result: result["challenge_id"])
    return tuple(results)


def canonical_checker_output(
    *,
    package_dir: Path | str = DEFAULT_PACKAGE_DIR,
    freeze_path: Path | str | None = None,
    ontology_path: Path | str = DEFAULT_ONTOLOGY_PATH,
) -> bytes:
    """Return compact, key-sorted UTF-8 output with one terminal LF."""

    results = check_corrected_challenges(
        package_dir=package_dir,
        freeze_path=freeze_path,
        ontology_path=ontology_path,
    )
    payload = json.dumps(
        list(results),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return payload + b"\n"


render_checker_output = canonical_checker_output
run_corrected_checker = check_corrected_challenges


def main() -> int:
    sys.stdout.buffer.write(canonical_checker_output())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
