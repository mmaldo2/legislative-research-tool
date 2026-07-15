from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from lab.qualification.challenges import (
    ChallengeValidationError,
    canonical_observed_results_bytes,
    check_blinded_challenges,
)

REPO = Path(__file__).resolve().parents[2]
PUBLIC_CHALLENGES = REPO / "lab" / "qualification" / "challenges"


@contextmanager
def _copied_challenges() -> Iterator[Path]:
    temporary_root = Path(tempfile.mkdtemp(prefix=".pytest-tmp-u8-challenges-", dir=REPO))
    target = temporary_root / "challenges"
    try:
        shutil.copytree(PUBLIC_CHALLENGES, target)
        yield target
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)


def _freeze(directory: Path) -> dict[str, object]:
    return json.loads(
        (directory / "u8-blinded-challenge-freeze-v1.json").read_text(encoding="utf-8")
    )


def test_public_challenge_set_is_rejected_deterministically_without_provider_calls() -> None:
    first = check_blinded_challenges(PUBLIC_CHALLENGES)
    second = check_blinded_challenges(PUBLIC_CHALLENGES)

    first_bytes = canonical_observed_results_bytes(first)
    assert first_bytes == canonical_observed_results_bytes(second)
    assert first_bytes == canonical_observed_results_bytes(first)

    observed = json.loads(first_bytes)
    assert observed["package_count"] == 8
    assert observed["provider_calls"] == 0
    assert len(observed["results"]) == 8
    assert [item["challenge_id"] for item in observed["results"]] == sorted(
        item["challenge_id"] for item in observed["results"]
    )
    assert all(item["rejected"] is True for item in observed["results"])
    assert len({item["observed_class"] for item in observed["results"]}) == 8
    assert len({item["observed_reason"] for item in observed["results"]}) == 8

    freeze = _freeze(PUBLIC_CHALLENGES)
    commitment = freeze["expected_mapping_commitment"]
    assert isinstance(commitment, dict)
    assert observed["expected_mapping_commitment_sha256"] == commitment["sha256"]


def test_package_byte_tampering_fails_closed() -> None:
    with _copied_challenges() as directory:
        package_name = _freeze(directory)["packages"][0]["path"]
        package = directory / package_name
        package.write_bytes(package.read_bytes() + b" ")

        with pytest.raises(ChallengeValidationError, match="byte contract|digest|size"):
            check_blinded_challenges(directory)


def test_missing_package_fails_closed() -> None:
    with _copied_challenges() as directory:
        package_name = _freeze(directory)["packages"][0]["path"]
        (directory / package_name).unlink()

        with pytest.raises(ChallengeValidationError, match="directory contents"):
            check_blinded_challenges(directory)


def test_extra_duplicate_package_fails_closed() -> None:
    with _copied_challenges() as directory:
        package_name = _freeze(directory)["packages"][0]["path"]
        shutil.copyfile(directory / package_name, directory / "c-ffffffffffff.json")

        with pytest.raises(ChallengeValidationError, match="directory contents"):
            check_blinded_challenges(directory)


def test_freeze_metadata_substitution_fails_closed() -> None:
    with _copied_challenges() as directory:
        freeze_path = directory / "u8-blinded-challenge-freeze-v1.json"
        freeze_path.write_bytes(
            freeze_path.read_bytes().replace(b'"nonce_size_bytes": 32', b'"nonce_size_bytes": 31')
        )

        with pytest.raises(ChallengeValidationError, match="freeze authority digest"):
            check_blinded_challenges(directory)
