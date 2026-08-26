"""Coordinator-only exact scoring for corrected U8 blinded challenges."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes
from .models import AuthorityModel

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_CANONICALIZATION = (
    "UTF-8 JSON; object keys lexicographically sorted recursively; arrays retain listed "
    "order; compact separators; ensure_ascii=false; no terminal newline"
)


class CorrectedExpectedChallengeEntry(AuthorityModel):
    challenge_id: str = Field(pattern=r"^c-[0-9a-f]{12}$")
    expected_label: str = Field(min_length=1)
    expected_reason_code: str = Field(min_length=1)
    package_sha256: str

    @model_validator(mode="after")
    def _package_identity(self) -> CorrectedExpectedChallengeEntry:
        if _SHA256.fullmatch(self.package_sha256) is None:
            raise ValueError("expected package identity must be a full lowercase SHA-256")
        return self


class CorrectedExpectedMappingPreimage(AuthorityModel):
    schema_version: Literal["u8.blinded_challenge.expected_mapping/v2"]
    entries: tuple[CorrectedExpectedChallengeEntry, ...]
    nonce: str

    @model_validator(mode="after")
    def _canonical_mapping(self) -> CorrectedExpectedMappingPreimage:
        if _SHA256.fullmatch(self.nonce) is None:
            raise ValueError("challenge reveal nonce must be 32 bytes of lowercase hex")
        ids = tuple(item.challenge_id for item in self.entries)
        hashes = tuple(item.package_sha256 for item in self.entries)
        if len(ids) != 8 or ids != tuple(sorted(set(ids))):
            raise ValueError("challenge reveal population is partial, duplicated, or reordered")
        if len(set(hashes)) != len(hashes):
            raise ValueError("challenge reveal reuses a package identity")
        return self

    def commitment_bytes(self) -> bytes:
        return json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")


class CorrectedChallengeReveal(AuthorityModel):
    schema_version: Literal["u8.blinded_challenge.reveal/v2"]
    checker_commit: str
    commitment_sha256: str
    freeze_sha256: str
    preimage: CorrectedExpectedMappingPreimage
    preimage_canonicalization: Literal[
        "UTF-8 JSON; object keys lexicographically sorted recursively; arrays retain listed "
        "order; compact separators; ensure_ascii=false; no terminal newline"
    ]
    preimage_size_bytes: Literal[2004]

    @model_validator(mode="after")
    def _opens_commitment(self) -> CorrectedChallengeReveal:
        if _COMMIT.fullmatch(self.checker_commit) is None:
            raise ValueError("challenge reveal must bind the exact checker commit")
        if (
            _SHA256.fullmatch(self.commitment_sha256) is None
            or _SHA256.fullmatch(self.freeze_sha256) is None
        ):
            raise ValueError("challenge reveal identities must be full lowercase SHA-256")
        if self.preimage_canonicalization != _CANONICALIZATION:
            raise ValueError("challenge reveal canonicalization differs")
        payload = self.preimage.commitment_bytes()
        if len(payload) != self.preimage_size_bytes:
            raise ValueError("challenge reveal preimage size differs from commitment")
        if hashlib.sha256(payload).hexdigest() != self.commitment_sha256:
            raise ValueError("challenge reveal does not open the public commitment")
        return self


class CorrectedChallengeScoreEntry(AuthorityModel):
    challenge_id: str
    package_sha256: str
    expected_label: str
    observed_label: str
    expected_reason_code: str
    observed_reason_code: str
    package_identity_match: bool
    label_exact_match: bool
    reason_code_exact_match: bool

    @property
    def exact_match(self) -> bool:
        return (
            self.package_identity_match
            and self.label_exact_match
            and self.reason_code_exact_match
        )


class CorrectedChallengeScoreReport(AuthorityModel):
    schema_version: Literal["u8.blinded_challenge.score/v2"] = (
        "u8.blinded_challenge.score/v2"
    )
    checker_commit: str
    freeze_sha256: str
    commitment_sha256: str
    expected_count: Literal[8] = 8
    observed_count: int
    exact_count: int
    entries: tuple[CorrectedChallengeScoreEntry, ...]
    label_leakage_detected: Literal[False] = False
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0

    @model_validator(mode="after")
    def _exact_population(self) -> CorrectedChallengeScoreReport:
        ids = tuple(item.challenge_id for item in self.entries)
        if ids != tuple(sorted(set(ids))) or len(ids) != self.expected_count:
            raise ValueError("challenge score population is partial, duplicated, or reordered")
        if self.observed_count != len(self.entries):
            raise ValueError("challenge observed count differs from score entries")
        if self.exact_count != sum(item.exact_match for item in self.entries):
            raise ValueError("challenge exact count is not recomputed from entries")
        return self

    @property
    def all_exact(self) -> bool:
        return self.exact_count == self.expected_count == self.observed_count

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self)


def _freeze_package_hashes(
    freeze_payload: bytes,
    *,
    expected_sha256: str,
) -> dict[str, str]:
    if sha256_bytes(freeze_payload) != expected_sha256:
        raise ValueError("corrected challenge freeze identity differs from reveal")
    try:
        freeze = json.loads(freeze_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("corrected challenge freeze is invalid JSON") from exc
    if not isinstance(freeze, dict) or freeze.get("schema_version") != (
        "u8.blinded_challenge.freeze/v2"
    ):
        raise ValueError("corrected challenge freeze schema differs")
    packages = freeze.get("packages")
    if not isinstance(packages, list) or len(packages) != 8:
        raise ValueError("corrected challenge freeze population differs")
    result: dict[str, str] = {}
    for entry in packages:
        if not isinstance(entry, dict) or set(entry) != {
            "challenge_id",
            "path",
            "sha256",
            "size_bytes",
        }:
            raise ValueError("corrected challenge freeze entry differs")
        challenge_id = entry.get("challenge_id")
        digest = entry.get("sha256")
        if (
            not isinstance(challenge_id, str)
            or not isinstance(digest, str)
            or _SHA256.fullmatch(digest) is None
            or challenge_id in result
        ):
            raise ValueError("corrected challenge freeze identity is invalid")
        result[challenge_id] = digest
    if tuple(result) != tuple(sorted(result)):
        raise ValueError("corrected challenge freeze population is not canonical")
    return result


def score_corrected_challenges(
    *,
    reveal_payload: bytes,
    freeze_payload: bytes,
    expected_checker_commit: str,
    observed: Sequence[Mapping[str, str]],
) -> CorrectedChallengeScoreReport:
    """Score exact labels and reason codes after the checker commit is frozen."""

    if _COMMIT.fullmatch(expected_checker_commit) is None:
        raise ValueError("expected checker authority must be an exact Git commit SHA")
    reveal = CorrectedChallengeReveal.model_validate_json(reveal_payload)
    if reveal.checker_commit != expected_checker_commit:
        raise ValueError("challenge reveal names another checker implementation")
    freeze_hashes = _freeze_package_hashes(
        freeze_payload,
        expected_sha256=reveal.freeze_sha256,
    )
    expected = {item.challenge_id: item for item in reveal.preimage.entries}
    if set(expected) != set(freeze_hashes):
        raise ValueError("revealed package population differs from frozen authority")

    observed_by_id: dict[str, Mapping[str, str]] = {}
    for item in observed:
        if set(item) != {"challenge_id", "label", "reason_code"}:
            raise ValueError("observed challenge result shape differs")
        challenge_id = item["challenge_id"]
        if challenge_id in observed_by_id:
            raise ValueError("observed challenge population is duplicated")
        observed_by_id[challenge_id] = item
    if set(expected) != set(observed_by_id):
        raise ValueError("observed challenge population differs from committed reveal")

    entries = []
    for challenge_id in sorted(expected):
        wanted = expected[challenge_id]
        actual = observed_by_id[challenge_id]
        frozen_package_sha256 = freeze_hashes[challenge_id]
        entries.append(
            CorrectedChallengeScoreEntry(
                challenge_id=challenge_id,
                package_sha256=wanted.package_sha256,
                expected_label=wanted.expected_label,
                observed_label=actual["label"],
                expected_reason_code=wanted.expected_reason_code,
                observed_reason_code=actual["reason_code"],
                package_identity_match=(
                    wanted.package_sha256 == frozen_package_sha256
                ),
                label_exact_match=wanted.expected_label == actual["label"],
                reason_code_exact_match=(
                    wanted.expected_reason_code == actual["reason_code"]
                ),
            )
        )
    return CorrectedChallengeScoreReport(
        checker_commit=expected_checker_commit,
        freeze_sha256=reveal.freeze_sha256,
        commitment_sha256=reveal.commitment_sha256,
        observed_count=len(observed_by_id),
        exact_count=sum(item.exact_match for item in entries),
        entries=tuple(entries),
    )


__all__ = [
    "CorrectedChallengeReveal",
    "CorrectedChallengeScoreEntry",
    "CorrectedChallengeScoreReport",
    "CorrectedExpectedChallengeEntry",
    "CorrectedExpectedMappingPreimage",
    "score_corrected_challenges",
]
