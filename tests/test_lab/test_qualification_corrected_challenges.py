from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from lab.qualification import corrected_challenges as checker


@pytest.fixture
def authority_copy(tmp_path: Path) -> tuple[Path, Path, Path]:
    package_dir = tmp_path / "corrected_v2"
    shutil.copytree(checker.DEFAULT_PACKAGE_DIR, package_dir)
    ontology_path = tmp_path / checker.DEFAULT_ONTOLOGY_PATH.name
    shutil.copy2(checker.DEFAULT_ONTOLOGY_PATH, ontology_path)
    freeze_path = package_dir / checker.FREEZE_FILENAME
    return package_dir, freeze_path, ontology_path


def _check(
    paths: tuple[Path, Path, Path],
) -> tuple[dict[str, str], ...]:
    package_dir, freeze_path, ontology_path = paths
    return checker.check_corrected_challenges(
        package_dir=package_dir,
        freeze_path=freeze_path,
        ontology_path=ontology_path,
    )


def _render(paths: tuple[Path, Path, Path]) -> bytes:
    package_dir, freeze_path, ontology_path = paths
    return checker.canonical_checker_output(
        package_dir=package_dir,
        freeze_path=freeze_path,
        ontology_path=ontology_path,
    )


def _load_packages(package_dir: Path) -> list[dict[str, object]]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(package_dir.glob("c-*.json"))
    ]


def _load_ontology(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_public_authority_authenticates_all_packages() -> None:
    results = checker.check_corrected_challenges()

    assert len(results) == 8
    assert [item["challenge_id"] for item in results] == sorted(
        item["challenge_id"] for item in results
    )
    assert len({item["challenge_id"] for item in results}) == 8
    assert all(
        set(item) == {"challenge_id", "label", "reason_code"}
        for item in results
    )


def test_all_public_semantic_classes_are_found_without_id_mapping(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, ontology_path = authority_copy
    packages = _load_packages(package_dir)
    ontology = _load_ontology(ontology_path)
    classes = ontology["classes"]
    assert isinstance(classes, list)

    expected_pairs = {
        (item["label"], item["reason_code"])
        for item in classes
        if isinstance(item, dict)
    }
    observed_pairs: set[tuple[str, str]] = set()

    for package in reversed(packages):
        classification = checker.classify_package(package)
        assert set(classification) == {"label", "reason_code"}
        observed_pairs.add(
            (
                classification["label"],
                classification["reason_code"],
            )
        )

    assert len(packages) == 8
    assert len(observed_pairs) == 8
    assert observed_pairs == expected_pairs


def test_package_id_does_not_determine_classification(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, _ = authority_copy

    for package in _load_packages(package_dir):
        original = checker.classify_package(package)
        package["challenge_id"] = "c-000000000000"
        assert checker.classify_package(package) == original


def test_zero_and_multiple_detector_matches_fail_closed(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, _ = authority_copy
    packages = _load_packages(package_dir)

    zero_match = {
        "challenge_id": "c-000000000000",
        "evidence": {"unrecognized_public_evidence": True},
        "schema_version": checker.PACKAGE_SCHEMA_VERSION,
    }
    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="exactly one ontology class",
    ):
        checker.classify_package(zero_match)

    source_package = next(
        package
        for package in packages
        if "source_relation" in package["evidence"]
    )
    ambiguity_package = next(
        package
        for package in packages
        if "public_resolution_observations" in package["evidence"]
    )
    combined_evidence = {
        **source_package["evidence"],
        **ambiguity_package["evidence"],
    }
    multiple_match = {
        "challenge_id": "c-000000000000",
        "evidence": combined_evidence,
        "schema_version": checker.PACKAGE_SCHEMA_VERSION,
    }
    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="exactly one ontology class",
    ):
        checker.classify_package(multiple_match)


def test_canonical_output_is_deterministic_and_byte_stable(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    first = _render(authority_copy)
    second = _render(authority_copy)
    decoded = json.loads(first)
    expected = (
        json.dumps(
            decoded,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )

    assert first == second == expected
    assert first.endswith(b"\n")
    assert not first.endswith(b"\n\n")
    assert b"\r" not in first
    assert not first.startswith(b"\xef\xbb\xbf")
    assert [item["challenge_id"] for item in decoded] == sorted(
        item["challenge_id"] for item in decoded
    )


def test_checker_uses_zero_provider_calls_and_zero_cost(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    results = _check(authority_copy)

    assert len(results) == 8
    assert checker.PROVIDER_CALLS_USED == 0
    assert checker.COST_USD == 0
    assert all(
        "provider" not in key.casefold() and "cost" not in key.casefold()
        for result in results
        for key in result
    )


@pytest.mark.parametrize("target", ["freeze", "ontology", "package"])
def test_authoritative_byte_tamper_fails_closed(
    authority_copy: tuple[Path, Path, Path],
    target: str,
) -> None:
    package_dir, freeze_path, ontology_path = authority_copy
    targets = {
        "freeze": freeze_path,
        "ontology": ontology_path,
        "package": next(package_dir.glob("c-*.json")),
    }
    path = targets[target]
    path.write_bytes(path.read_bytes() + b"\n")

    with pytest.raises(checker.ChallengeIntegrityError):
        _check(authority_copy)


def test_semantically_equivalent_ontology_substitution_is_rejected(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, freeze_path, ontology_path = authority_copy
    ontology = _load_ontology(ontology_path)
    substituted = ontology_path.with_name("substituted-ontology.json")
    substituted.write_text(
        json.dumps(
            ontology,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="ontology bytes differ",
    ):
        checker.check_corrected_challenges(
            package_dir=package_dir,
            freeze_path=freeze_path,
            ontology_path=substituted,
        )


def test_direct_classifier_rejects_substituted_ontology_pairs(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, ontology_path = authority_copy
    ontology = _load_ontology(ontology_path)
    classes = ontology["classes"]
    assert isinstance(classes, list)
    pairs = {
        item["label"]: item["reason_code"]
        for item in classes
        if isinstance(item, dict)
    }
    first_label = next(iter(pairs))
    pairs[first_label] = "substituted_reason"
    package = _load_packages(package_dir)[0]

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="unauthenticated ontology pairs",
    ):
        checker.classify_package(package, ontology_pairs=pairs)


def test_freeze_cannot_self_authorize_provider_calls(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    _, freeze_path, _ = authority_copy
    text = freeze_path.read_text(encoding="utf-8")
    freeze_path.write_text(
        text.replace(
            '"provider_calls_authorized": 0',
            '"provider_calls_authorized": 1',
            1,
        ),
        encoding="utf-8",
        newline="\n",
    )

    with pytest.raises(checker.ChallengeIntegrityError):
        _check(authority_copy)


def test_missing_package_fails_closed(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, _ = authority_copy
    next(package_dir.glob("c-*.json")).unlink()

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="missing, extra, or case-mismatched",
    ):
        _check(authority_copy)


def test_extra_directory_entry_fails_closed(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, _ = authority_copy
    (package_dir / "unexpected.json").write_text(
        "{}\n",
        encoding="utf-8",
        newline="\n",
    )

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="missing, extra, or case-mismatched",
    ):
        _check(authority_copy)


def test_case_mismatched_package_filename_fails_closed(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, _ = authority_copy
    original = next(package_dir.glob("c-*.json"))
    intermediate = package_dir / "case-rename.tmp"
    mismatched = package_dir / original.name.upper()
    original.rename(intermediate)
    intermediate.rename(mismatched)

    with pytest.raises(checker.ChallengeIntegrityError):
        _check(authority_copy)


def test_duplicate_package_id_fails_closed(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    package_dir, _, _ = authority_copy
    package_paths = sorted(package_dir.glob("c-*.json"))
    first = json.loads(package_paths[0].read_text(encoding="utf-8"))
    second_path = package_paths[1]
    second = json.loads(second_path.read_text(encoding="utf-8"))
    second["challenge_id"] = first["challenge_id"]
    second_path.write_text(
        json.dumps(second, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    with pytest.raises(checker.ChallengeIntegrityError):
        _check(authority_copy)


def test_label_key_and_value_leakage_are_rejected(
    authority_copy: tuple[Path, Path, Path],
) -> None:
    _, freeze_path, ontology_path = authority_copy
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    controls = freeze["label_leakage_controls"]
    forbidden_keys = {
        item.casefold()
        for item in controls["forbidden_package_keys_casefolded"]
    }
    forbidden_values = tuple(
        item.casefold()
        for item in controls[
            "forbidden_package_value_substrings_casefolded"
        ]
    )
    ontology = _load_ontology(ontology_path)
    classes = ontology["classes"]
    assert isinstance(classes, list)
    leaked_label = classes[0]["label"]

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="forbidden package key",
    ):
        checker._scan_for_leakage(  # noqa: SLF001
            {"LaBeL": "opaque"},
            forbidden_keys,
            forbidden_values,
        )

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="ontology value leaked",
    ):
        checker._scan_for_leakage(  # noqa: SLF001
            {"note": leaked_label.upper()},
            forbidden_keys,
            forbidden_values,
        )


@pytest.mark.parametrize(
    "payload",
    [
        b'\xef\xbb\xbf{"a":1}\n',
        b'{"a":1}\r\n',
        b'{"a":1}',
        b'{"a":1}\n\n',
        b'{"a":1,"a":2}\n',
        b'{"a":NaN}\n',
        b'{"a":Infinity}\n',
    ],
    ids=[
        "bom",
        "crlf",
        "missing-terminal-lf",
        "duplicate-terminal-lf",
        "duplicate-key",
        "nan",
        "infinity",
    ],
)
def test_noncanonical_duplicate_and_nonfinite_json_are_rejected(
    payload: bytes,
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.json"

    with pytest.raises(checker.ChallengeIntegrityError):
        checker._parse_json_bytes(payload, source)  # noqa: SLF001


def test_strict_canonical_json_parser_accepts_valid_object(
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.json"

    assert checker._parse_json_bytes(  # noqa: SLF001
        b'{"a":1}\n',
        source,
    ) == {"a": 1}


def test_relative_package_path_fails_closed() -> None:
    relative_package_dir = Path(
        "lab/qualification/challenges/corrected_v2"
    )

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="absolute and direct",
    ):
        checker.check_corrected_challenges(
            package_dir=relative_package_dir,
            freeze_path=relative_package_dir / checker.FREEZE_FILENAME,
            ontology_path=checker.DEFAULT_ONTOLOGY_PATH,
        )


def test_freeze_outside_package_directory_fails_closed(
    authority_copy: tuple[Path, Path, Path],
    tmp_path: Path,
) -> None:
    package_dir, freeze_path, ontology_path = authority_copy
    outside_freeze = tmp_path / "outside-freeze.json"
    shutil.copy2(freeze_path, outside_freeze)

    with pytest.raises(checker.ChallengeIntegrityError):
        checker.check_corrected_challenges(
            package_dir=package_dir,
            freeze_path=outside_freeze,
            ontology_path=ontology_path,
        )


def test_symlinked_package_file_fails_closed_when_supported(
    authority_copy: tuple[Path, Path, Path],
    tmp_path: Path,
) -> None:
    package_dir, _, _ = authority_copy
    package_path = next(package_dir.glob("c-*.json"))
    target = tmp_path / "symlink-target.json"
    shutil.copy2(package_path, target)
    package_path.unlink()
    try:
        package_path.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"file symlinks unavailable: {exc}")

    with pytest.raises(checker.ChallengeIntegrityError):
        _check(authority_copy)


def test_symlinked_package_directory_fails_closed_when_supported(
    authority_copy: tuple[Path, Path, Path],
    tmp_path: Path,
) -> None:
    package_dir, _, ontology_path = authority_copy
    linked_dir = tmp_path / "linked-corrected-v2"
    try:
        linked_dir.symlink_to(package_dir, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlinks unavailable: {exc}")

    with pytest.raises(checker.ChallengeIntegrityError):
        checker.check_corrected_challenges(
            package_dir=linked_dir,
            freeze_path=linked_dir / checker.FREEZE_FILENAME,
            ontology_path=ontology_path,
        )


def test_hardlinked_package_file_fails_closed_when_supported(
    authority_copy: tuple[Path, Path, Path],
    tmp_path: Path,
) -> None:
    package_dir, _, _ = authority_copy
    package_path = next(package_dir.glob("c-*.json"))
    target = tmp_path / "hardlink-target.json"
    shutil.copy2(package_path, target)
    package_path.unlink()
    try:
        os.link(target, package_path)
    except OSError as exc:
        pytest.skip(f"hard links unavailable: {exc}")

    with pytest.raises(
        checker.ChallengeIntegrityError,
        match="linked file is prohibited",
    ):
        _check(authority_copy)
