"""Prospectively frozen, outcome-blind U8B checkpoint-selection contract.

This module contains only the pure eligibility and selection rules plus the
preregistration record builder.  Candidate-pool construction and finalized
selection artifacts deliberately live outside this prospective boundary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_finalization_authority import SELECTION_SEED, SELECTION_STRATA
from .u8b_selection_feasibility_authority import U8BSelectionFeasibilityAuthority

ALGORITHM_VERSION = "u8b-selection-hash-min/v1"
PARENT_AUTHORITY_COMMIT_SHA = "9e667fe0409c741a7702d27dd02e9cdcc00c38f8"
PARENT_AUTHORITY_PATH = "lab/qualification/specs/u8b_selection_feasibility_authority.json"
DOC_PATH = "docs/plans/2026-07-17-u8b-selection-algorithm-prereg.md"
MODULE_PATH = "lab/qualification/u8b_selection_algorithm.py"
POOL_PER_STRATUM = 64


def _normalized_prompt(value: str) -> str:
    return " ".join(value.split()).casefold()


def _canonical_tuple(value: tuple[str, ...]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class SelectionCandidate(AuthorityModel):
    """One fully gold-frozen candidate offered to the selection contract."""

    schema_version: Literal["u8b-selection-candidate/v1"] = "u8b-selection-candidate/v1"
    candidate_id: str = Field(min_length=1)
    stratum: str = Field(min_length=1)
    template_id: str = Field(min_length=1)
    params: dict[str, Any]
    prompt: str = Field(min_length=1)
    gold: Any
    grader: str = Field(min_length=1)
    is_refusal: bool
    refusal_reason: str | None
    supervised_target_member_ids: tuple[str, ...] = ()
    semantic_entity_tuple: tuple[str, ...]
    task_specific_target_event_ids: tuple[str, ...] = ()
    fictional_components: tuple[str, ...] = ()
    pair_bound_gold_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    ambiguity_candidate_ids: tuple[str, ...] = ()
    refusal_target_identity: str | None = None
    determining_evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExposureIndex(AuthorityModel):
    """Role-aware overlap index over the declared materialized sources."""

    schema_version: Literal["u8b-selection-exposure-index/v1"] = (
        "u8b-selection-exposure-index/v1"
    )
    training_target_members: set[str] = Field(default_factory=set)
    historical_member_mentions: set[str] = Field(default_factory=set)
    candidate_ids: set[str] = Field(default_factory=set)
    normalized_prompts: set[str] = Field(default_factory=set)
    semantic_entity_tuples: set[str] = Field(default_factory=set)
    pair_bound_gold_sha256: set[str] = Field(default_factory=set)
    ambiguity_candidate_ids: set[str] = Field(default_factory=set)
    fictional_components: set[str] = Field(default_factory=set)
    task_specific_target_event_ids: set[str] = Field(default_factory=set)
    refusal_target_identities: set[str] = Field(default_factory=set)


class CandidateDecision(AuthorityModel):
    """Deterministic eligibility result with veto and audit reasons separated."""

    schema_version: Literal["u8b-selection-candidate-decision/v1"] = (
        "u8b-selection-candidate-decision/v1"
    )
    candidate: SelectionCandidate
    eligible: bool
    rejection_reasons: tuple[str, ...]
    audit_overlaps: tuple[str, ...]


def evaluate_candidate(candidate: SelectionCandidate, index: ExposureIndex) -> CandidateDecision:
    """Apply only prospectively frozen, role-scoped overlap predicates."""

    rejection_reasons: list[str] = []
    audit_overlaps: list[str] = []
    members = set(candidate.supervised_target_member_ids)

    if members & index.training_target_members:
        rejection_reasons.append("training_target_member_overlap")
    if candidate.candidate_id in index.candidate_ids:
        rejection_reasons.append("candidate_id_overlap")
    if _normalized_prompt(candidate.prompt) in index.normalized_prompts:
        rejection_reasons.append("normalized_prompt_overlap")
    if _canonical_tuple(candidate.semantic_entity_tuple) in index.semantic_entity_tuples:
        rejection_reasons.append("semantic_entity_tuple_overlap")
    if (
        candidate.pair_bound_gold_sha256 is not None
        and candidate.pair_bound_gold_sha256 in index.pair_bound_gold_sha256
    ):
        rejection_reasons.append("pair_bound_gold_overlap")
    if set(candidate.ambiguity_candidate_ids) & index.ambiguity_candidate_ids:
        rejection_reasons.append("ambiguity_candidate_set_overlap")
    if set(candidate.fictional_components) & index.fictional_components:
        rejection_reasons.append("fictional_component_overlap")
    if set(candidate.task_specific_target_event_ids) & index.task_specific_target_event_ids:
        rejection_reasons.append("task_specific_target_event_overlap")
    if (
        candidate.refusal_target_identity is not None
        and candidate.refusal_target_identity in index.refusal_target_identities
    ):
        rejection_reasons.append("refusal_target_identity_overlap")

    if members & index.historical_member_mentions:
        audit_overlaps.append("historical_member_mention")

    return CandidateDecision(
        candidate=candidate,
        eligible=not rejection_reasons,
        rejection_reasons=tuple(rejection_reasons),
        audit_overlaps=tuple(audit_overlaps),
    )


def _selection_key(candidate: SelectionCandidate) -> tuple[str, str]:
    payload = canonical_json_bytes(
        {
            "algorithm_version": ALGORITHM_VERSION,
            "selection_seed": SELECTION_SEED,
            "stratum": candidate.stratum,
            "candidate_id": candidate.candidate_id,
        }
    )
    return hashlib.sha256(payload).hexdigest(), candidate.candidate_id


def select_cases(
    candidates: list[SelectionCandidate],
    index: ExposureIndex,
    *,
    expected_strata: tuple[str, ...] = SELECTION_STRATA,
) -> tuple[SelectionCandidate, ...]:
    """Select the SHA-256 minimum eligible case in every required stratum."""

    if len(expected_strata) != len(set(expected_strata)):
        raise ValueError("expected_strata contains duplicates")
    candidate_ids = [candidate.candidate_id for candidate in candidates]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError("candidate_id must be unique across the selection pool")

    eligible: dict[str, list[SelectionCandidate]] = {stratum: [] for stratum in expected_strata}
    for candidate in candidates:
        if candidate.stratum not in eligible:
            raise ValueError(f"unexpected selection stratum: {candidate.stratum}")
        decision = evaluate_candidate(candidate, index)
        if decision.eligible:
            eligible[candidate.stratum].append(candidate)

    missing = tuple(stratum for stratum in expected_strata if not eligible[stratum])
    if missing:
        raise ValueError(f"no eligible candidate for strata: {', '.join(missing)}")
    return tuple(min(eligible[stratum], key=_selection_key) for stratum in expected_strata)


class SelectionAlgorithmPrereg(AuthorityModel):
    """Self-hashed record freezing the algorithm before pool materialization."""

    schema_version: Literal["u8b-selection-algorithm-prereg/v1"] = (
        "u8b-selection-algorithm-prereg/v1"
    )
    parent_authority_commit_sha: Literal[PARENT_AUTHORITY_COMMIT_SHA] = (
        PARENT_AUTHORITY_COMMIT_SHA
    )
    parent_authority_path: Literal[PARENT_AUTHORITY_PATH] = PARENT_AUTHORITY_PATH
    parent_authority_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    algorithm_version: Literal[ALGORITHM_VERSION] = ALGORITHM_VERSION
    selection_seed: Literal[SELECTION_SEED] = SELECTION_SEED
    pool_per_stratum: Literal[POOL_PER_STRATUM] = POOL_PER_STRATUM
    pool_per_stratum_rule: Literal["maximum_cap_not_minimum"] = "maximum_cap_not_minimum"
    selection_strata: tuple[str, ...] = SELECTION_STRATA
    fixed_window_families: tuple[str, ...] = (
        "briefing",
        "member_summary",
        "covoting",
        "pairwise2",
    )
    fixed_window_congress: Literal["117"] = "117"
    fixed_window_chamber: Literal["house"] = "house"
    party_window_rule: Literal["all_completed_pre_118_house_windows_then_hash_min"] = (
        "all_completed_pre_118_house_windows_then_hash_min"
    )
    completed_party_window_definition: Literal[
        "bill_linked_house_sessions_with_congress_number_below_118"
    ] = "bill_linked_house_sessions_with_congress_number_below_118"
    party_unique_covering_span_required: Literal[True] = True
    party_switcher_requires_asof_differs_from_normalized_current: Literal[True] = True
    party_switcher_requires_multiple_asof_parties_in_year: Literal[True] = True
    training_target_member_overlap: Literal["veto"] = "veto"
    historical_member_mention_alone: Literal["audit_only"] = "audit_only"
    exact_exposure_overlaps: Literal["veto"] = "veto"
    declared_materialized_sources_complete: Literal[True] = True
    unrecorded_historical_exposure_not_ruled_out: Literal[True] = True
    u3_complete_candidate_ledger_required: Literal[True] = True
    round6_intake_is_exposure_only: Literal[True] = True
    round6_cases_can_enter_selection: Literal[False] = False
    source_and_gold_freeze_required_before_selection: Literal[True] = True
    hash_minimum_per_stratum: Literal[True] = True
    seed_search_permitted: Literal[False] = False
    selection_pool_generated: Literal[False] = False
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["PREREGISTERED/NO_POOL/NO_OUTCOME"] = (
        "PREREGISTERED/NO_POOL/NO_OUTCOME"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> SelectionAlgorithmPrereg:
        if self.selection_strata != SELECTION_STRATA:
            raise ValueError("U8B selection strata differ from frozen authority")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("U8B selection algorithm prereg digest differs")
        return self


def build_selection_algorithm_prereg(repo: Path) -> SelectionAlgorithmPrereg:
    repo = repo.resolve()
    parent_bytes = (repo / PARENT_AUTHORITY_PATH).read_bytes()
    parent = U8BSelectionFeasibilityAuthority.model_validate_json(parent_bytes)
    values = {
        "parent_authority_file_sha256": sha256_bytes(parent_bytes),
        "parent_authority_record_sha256": parent.record_sha256,
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
    }
    draft = SelectionAlgorithmPrereg.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return SelectionAlgorithmPrereg(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_selection_algorithm_prereg(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CandidateDecision",
    "ExposureIndex",
    "SelectionAlgorithmPrereg",
    "SelectionCandidate",
    "build_selection_algorithm_prereg",
    "evaluate_candidate",
    "select_cases",
]
