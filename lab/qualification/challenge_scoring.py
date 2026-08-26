"""Coordinator-only reveal and exact scoring for the frozen U8 challenge checker."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes
from .challenges import BlindedChallengeResults
from .models import AuthorityModel

_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")


class ExpectedChallengeEntry(AuthorityModel):
    challenge_id: str = Field(pattern=r"^c-[0-9a-f]{12}$")
    expected_label: str = Field(min_length=1)
    expected_reason: str = Field(min_length=1)
    package_sha256: str

    @model_validator(mode="after")
    def _package_identity(self) -> ExpectedChallengeEntry:
        if not _SHA256.fullmatch(self.package_sha256):
            raise ValueError("expected package identity must be a full lowercase SHA-256")
        return self


class ExpectedMappingPreimage(AuthorityModel):
    schema_version: Literal["u8.blinded_challenge.expected_mapping/v1"]
    entries: tuple[ExpectedChallengeEntry, ...]
    nonce: str

    @model_validator(mode="after")
    def _canonical_mapping(self) -> ExpectedMappingPreimage:
        if not _SHA256.fullmatch(self.nonce):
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


class BlindedChallengeReveal(AuthorityModel):
    schema_version: Literal["u8.blinded_challenge.reveal/v1"]
    checker_commit: str
    commitment_sha256: str
    preimage: ExpectedMappingPreimage
    preimage_canonicalization: Literal[
        "UTF-8 JSON; object keys lexicographically sorted recursively; arrays retain listed "
        "order; compact separators; ensure_ascii=false; no terminal newline"
    ]
    preimage_size_bytes: Literal[2843]

    @model_validator(mode="after")
    def _opens_commitment(self) -> BlindedChallengeReveal:
        if not _COMMIT.fullmatch(self.checker_commit):
            raise ValueError("challenge reveal must bind the exact checker commit")
        if not _SHA256.fullmatch(self.commitment_sha256):
            raise ValueError("challenge reveal commitment must be a full lowercase SHA-256")
        payload = self.preimage.commitment_bytes()
        if len(payload) != self.preimage_size_bytes:
            raise ValueError("challenge reveal preimage size differs from its public commitment")
        if hashlib.sha256(payload).hexdigest() != self.commitment_sha256:
            raise ValueError("challenge reveal does not open the public commitment")
        return self


class ChallengeScoreEntry(AuthorityModel):
    challenge_id: str
    package_sha256: str
    expected_label: str
    observed_label: str
    expected_reason: str
    observed_reason: str
    package_identity_match: bool
    label_exact_match: bool
    reason_exact_match: bool

    @property
    def exact_match(self) -> bool:
        return self.package_identity_match and self.label_exact_match and self.reason_exact_match


class BlindedChallengeScoreReport(AuthorityModel):
    schema_version: Literal["u8.blinded_challenge.score/v1"] = (
        "u8.blinded_challenge.score/v1"
    )
    checker_commit: str
    commitment_sha256: str
    expected_count: Literal[8] = 8
    observed_count: int
    exact_count: int
    entries: tuple[ChallengeScoreEntry, ...]
    label_leakage_detected: Literal[False] = False
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0

    @model_validator(mode="after")
    def _exact_population(self) -> BlindedChallengeScoreReport:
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


def score_blinded_challenges(
    *,
    reveal_payload: bytes,
    expected_checker_commit: str,
    observed: BlindedChallengeResults,
) -> BlindedChallengeScoreReport:
    """Reveal and score only after the checker implementation commit is immutable."""

    if not _COMMIT.fullmatch(expected_checker_commit):
        raise ValueError("expected checker authority must be an exact Git commit SHA")
    reveal = BlindedChallengeReveal.model_validate_json(reveal_payload)
    if reveal.checker_commit != expected_checker_commit:
        raise ValueError("challenge reveal names another checker implementation")
    if observed.expected_mapping_commitment_sha256 != reveal.commitment_sha256:
        raise ValueError("checker output and reveal bind different expected mappings")
    expected = {item.challenge_id: item for item in reveal.preimage.entries}
    observed_by_id = {item.challenge_id: item for item in observed.results}
    if set(expected) != set(observed_by_id) or len(observed_by_id) != len(observed.results):
        raise ValueError("observed challenge population differs from the committed reveal")
    entries = []
    for challenge_id in sorted(expected):
        wanted = expected[challenge_id]
        actual = observed_by_id[challenge_id]
        entries.append(
            ChallengeScoreEntry(
                challenge_id=challenge_id,
                package_sha256=wanted.package_sha256,
                expected_label=wanted.expected_label,
                observed_label=actual.observed_class,
                expected_reason=wanted.expected_reason,
                observed_reason=actual.observed_reason,
                package_identity_match=wanted.package_sha256 == actual.package_sha256,
                label_exact_match=wanted.expected_label == actual.observed_class,
                reason_exact_match=wanted.expected_reason == actual.observed_reason,
            )
        )
    return BlindedChallengeScoreReport(
        checker_commit=expected_checker_commit,
        commitment_sha256=reveal.commitment_sha256,
        observed_count=len(observed.results),
        exact_count=sum(item.exact_match for item in entries),
        entries=tuple(entries),
    )


__all__ = [
    "BlindedChallengeReveal",
    "BlindedChallengeScoreReport",
    "ChallengeScoreEntry",
    "ExpectedChallengeEntry",
    "ExpectedMappingPreimage",
    "score_blinded_challenges",
]
