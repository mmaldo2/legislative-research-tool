"""Outcome-blind primary and dormant-reserve selection for U8B Gate 2 V2."""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .models import AuthorityModel
from .u8b_gate2_execution import FREEZE_ARCHIVE_PATH
from .u8b_selection_algorithm import ExposureIndex, SelectionCandidate, evaluate_candidate
from .u8b_topup_selection import TopupDecision, _selection_key

ORIGINAL_EXPOSED_CANDIDATE_ID = "458e89a202d162ebd1c641c6f8f8497d3c4e4a965b2d247f71b433193d60ac5a"
SUCCESSOR_EXPOSED_CANDIDATE_ID = "aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e"
RETIRED_CANDIDATE_IDS = frozenset({ORIGINAL_EXPOSED_CANDIDATE_ID, SUCCESSOR_EXPOSED_CANDIDATE_ID})


@dataclass(frozen=True)
class Gate2V2Selection:
    primary_candidates: tuple[SelectionCandidate, ...]
    reserve_candidates: tuple[SelectionCandidate, ...]
    replacement_pool_candidates: tuple[SelectionCandidate, ...]
    replacement_candidate_id: str
    primary_payload: bytes
    reserve_payload: bytes
    primary_sha256: str
    reserve_sha256: str


class Gate2V2IdentityFreezeRecord(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-primary-identity-freeze/v1"] = (
        "u8b-gate2-v2-primary-identity-freeze/v1"
    )
    primary_identities_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reserve_order_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    primary_positions: Literal[162] = 162
    reserve_positions: int = Field(ge=1)
    replacement_candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    retired_candidate_ids: tuple[str, str]
    primary_size_bytes: int = Field(gt=0)
    reserve_size_bytes: int = Field(gt=0)
    provider_calls: Literal[0] = 0
    execution_authorized: Literal[False] = False
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2V2IdentityFreezeRecord:
        if self.retired_candidate_ids != tuple(sorted(RETIRED_CANDIDATE_IDS)):
            raise ValueError("V2 freeze retired identity population differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("V2 identity freeze digest differs")
        return self


@dataclass(frozen=True)
class Gate2V2IdentityFreeze:
    record: Gate2V2IdentityFreezeRecord
    archive_payload: bytes


def candidate_sort_key(candidate: SelectionCandidate) -> tuple[str, str]:
    """Expose the already-frozen hash-minimum order without adding a new seed."""

    return _selection_key(candidate)


def _candidate_rows(payload: bytes) -> tuple[SelectionCandidate, ...]:
    if not payload or not payload.endswith(b"\n"):
        raise ValueError("Gate 2 identity JSONL is empty or torn")
    return tuple(SelectionCandidate.model_validate_json(line) for line in payload.splitlines())


def _index_values(index: ExposureIndex) -> dict[str, set[str]]:
    return {
        name: set(getattr(index, name))
        for name in ExposureIndex.model_fields
        if name != "schema_version"
    }


def _add_candidate(values: dict[str, set[str]], candidate: SelectionCandidate) -> None:
    values["training_target_members"].update(candidate.supervised_target_member_ids)
    values["candidate_ids"].add(candidate.candidate_id)
    values["normalized_prompts"].add(" ".join(candidate.prompt.split()).casefold())
    values["semantic_entity_tuples"].add(
        json.dumps(candidate.semantic_entity_tuple, ensure_ascii=False, separators=(",", ":"))
    )
    if candidate.pair_bound_gold_sha256:
        values["pair_bound_gold_sha256"].add(candidate.pair_bound_gold_sha256)
    values["ambiguity_candidate_ids"].update(candidate.ambiguity_candidate_ids)
    values["fictional_components"].update(candidate.fictional_components)
    values["task_specific_target_event_ids"].update(candidate.task_specific_target_event_ids)
    if candidate.refusal_target_identity:
        values["refusal_target_identities"].add(candidate.refusal_target_identity)


def build_exposure_index(candidates: tuple[SelectionCandidate, ...]) -> ExposureIndex:
    values = {name: set() for name in ExposureIndex.model_fields if name != "schema_version"}
    for candidate in candidates:
        _add_candidate(values, candidate)
    return ExposureIndex(**values)


def select_reserve_order(
    candidates: tuple[SelectionCandidate, ...],
    *,
    initial_index: ExposureIndex,
    retired_ids: frozenset[str] = RETIRED_CANDIDATE_IDS,
) -> tuple[SelectionCandidate, ...]:
    """Accept candidates in frozen order while extending overlap exposure after each choice."""

    values = _index_values(initial_index)
    accepted: list[SelectionCandidate] = []
    seen: set[str] = set()
    for candidate in sorted(candidates, key=candidate_sort_key):
        if candidate.candidate_id in seen:
            raise ValueError("reserve universe repeats a candidate identity")
        seen.add(candidate.candidate_id)
        if candidate.candidate_id in retired_ids:
            continue
        index = ExposureIndex(**values)
        if not evaluate_candidate(candidate, index).eligible:
            continue
        accepted.append(candidate)
        _add_candidate(values, candidate)
    return tuple(accepted)


def _payload(candidates: tuple[SelectionCandidate, ...]) -> bytes:
    return b"".join(canonical_json_bytes(candidate) + b"\n" for candidate in candidates)


def build_gate2_v2_selection(repo: Path) -> Gate2V2Selection:
    """Rebuild V2 identities solely from the original committed candidate freeze."""

    with zipfile.ZipFile(repo.resolve() / FREEZE_ARCHIVE_PATH) as archive:
        selected = list(_candidate_rows(archive.read("selected_identities.jsonl")))
        decisions = tuple(
            TopupDecision.model_validate_json(line)
            for line in archive.read("decisions.jsonl").splitlines()
        )
    if len(selected) != 162 or selected[0].candidate_id != ORIGINAL_EXPOSED_CANDIDATE_ID:
        raise ValueError("original Gate 2 primary identity universe differs")

    retained = tuple(selected[1:])
    retained_ids = {candidate.candidate_id for candidate in retained}
    retained_index = build_exposure_index(retained)
    replacement_pool = tuple(
        sorted(
            (
                decision.candidate
                for decision in decisions
                if decision.eligible
                and decision.candidate.stratum == selected[0].stratum
                and decision.candidate.candidate_id not in retained_ids
                and decision.candidate.candidate_id not in RETIRED_CANDIDATE_IDS
                and evaluate_candidate(decision.candidate, retained_index).eligible
            ),
            key=candidate_sort_key,
        )
    )
    if not replacement_pool:
        raise ValueError("no fresh Gate 2 V2 replacement remains")

    replacement = replacement_pool[0]
    selected[0] = replacement
    primary = tuple(selected)
    primary_ids = {candidate.candidate_id for candidate in primary}
    if len(primary_ids) != 162 or primary_ids & RETIRED_CANDIDATE_IDS:
        raise ValueError("Gate 2 V2 primary identities are not fresh and unique")

    reserve_universe = tuple(
        decision.candidate
        for decision in decisions
        if decision.eligible and decision.candidate.candidate_id not in primary_ids
    )
    reserve = select_reserve_order(
        reserve_universe,
        initial_index=build_exposure_index(primary),
    )
    reserve_ids = {candidate.candidate_id for candidate in reserve}
    if len(reserve_ids) != len(reserve) or reserve_ids & primary_ids:
        raise ValueError("Gate 2 V2 reserve identities are not disjoint and unique")

    primary_payload = _payload(primary)
    reserve_payload = _payload(reserve)
    return Gate2V2Selection(
        primary_candidates=primary,
        reserve_candidates=reserve,
        replacement_pool_candidates=replacement_pool,
        replacement_candidate_id=replacement.candidate_id,
        primary_payload=primary_payload,
        reserve_payload=reserve_payload,
        primary_sha256=sha256_bytes(primary_payload),
        reserve_sha256=sha256_bytes(reserve_payload),
    )


def _deterministic_zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, members[name])
    return buffer.getvalue()


def build_gate2_v2_identity_freeze(repo: Path) -> Gate2V2IdentityFreeze:
    selection = build_gate2_v2_selection(repo)
    values = {
        "primary_identities_sha256": selection.primary_sha256,
        "reserve_order_sha256": selection.reserve_sha256,
        "reserve_positions": len(selection.reserve_candidates),
        "replacement_candidate_id": selection.replacement_candidate_id,
        "retired_candidate_ids": tuple(sorted(RETIRED_CANDIDATE_IDS)),
        "primary_size_bytes": len(selection.primary_payload),
        "reserve_size_bytes": len(selection.reserve_payload),
    }
    draft = Gate2V2IdentityFreezeRecord.model_construct(**values, record_sha256="0" * 64)
    unsigned = draft.model_dump(mode="json", exclude={"record_sha256"})
    record = Gate2V2IdentityFreezeRecord(**values, record_sha256=sha256_digest(unsigned))
    archive_payload = _deterministic_zip(
        {
            "freeze_record.json": canonical_json_bytes(record),
            "primary_identities.jsonl": selection.primary_payload,
            "reserve_order.jsonl": selection.reserve_payload,
        }
    )
    return Gate2V2IdentityFreeze(record=record, archive_payload=archive_payload)


def verify_gate2_v2_identity_freeze(payload: bytes) -> Gate2V2IdentityFreezeRecord:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
        expected_names = [
            "freeze_record.json",
            "primary_identities.jsonl",
            "reserve_order.jsonl",
        ]
        if names != expected_names or len(names) != len(set(names)):
            raise ValueError("V2 identity freeze member order or population differs")
        members = {name: archive.read(name) for name in names}
    record = validate_canonical_bytes(members["freeze_record.json"], Gate2V2IdentityFreezeRecord)
    if (
        sha256_bytes(members["primary_identities.jsonl"]) != record.primary_identities_sha256
        or sha256_bytes(members["reserve_order.jsonl"]) != record.reserve_order_sha256
        or len(members["primary_identities.jsonl"].splitlines()) != record.primary_positions
        or len(members["reserve_order.jsonl"].splitlines()) != record.reserve_positions
        or len(members["primary_identities.jsonl"]) != record.primary_size_bytes
        or len(members["reserve_order.jsonl"]) != record.reserve_size_bytes
    ):
        raise ValueError("V2 identity freeze contents differ from its record")
    return record  # type: ignore[return-value]


__all__ = [
    "Gate2V2Selection",
    "Gate2V2IdentityFreeze",
    "Gate2V2IdentityFreezeRecord",
    "ORIGINAL_EXPOSED_CANDIDATE_ID",
    "RETIRED_CANDIDATE_IDS",
    "SUCCESSOR_EXPOSED_CANDIDATE_ID",
    "build_exposure_index",
    "build_gate2_v2_identity_freeze",
    "build_gate2_v2_selection",
    "candidate_sort_key",
    "select_reserve_order",
    "verify_gate2_v2_identity_freeze",
]
