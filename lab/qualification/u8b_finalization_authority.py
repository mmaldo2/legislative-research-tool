"""Append-only authority correcting the U8B finalization evidence standard."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write

AUTHORITY_DOC_PATH = "docs/plans/2026-07-17-u8b-finalization-authority-correction.md"
PREDECESSOR_BLOCKER_PATH = "lab/qualification/specs/u8b_preflight_finalization_blocked.json"
CORPUS_AUTHENTICATION_PATH = "lab/qualification/specs/u8b_corpus_authentication.json"
ROUND6_COMMIT_SHA = "90a97b952bff539facd5664f4227b2f20dc4a841"
ROUND6_SNAPSHOT_PATH = "lab/runs/round6_twin_intake_instances.jsonl"
SELECTION_SEED = "u8b-selection-v2-2026-07-17"

STRICT_VETO_AXES = (
    "instance_or_candidate_id",
    "normalized_prompt",
    "supervised_target_member_ids",
    "same_task_semantic_entity_tuple",
    "pair_bound_gold",
    "ambiguity_candidate_set",
    "fictional_component",
)
CONDITIONAL_VETO_AXES = (
    "task_specific_target_event_id",
    "refusal_missing_or_ambiguous_identity",
)
AUDIT_ONLY_AXES = (
    "family_and_stratum",
    "split_assignment",
    "template_and_construction_class",
    "raw_legislative_source_identity",
    "model_visible_evidence_member_ids",
    "evidence_vote_event_ids",
    "canonical_target_value_alone",
)
SELECTION_STRATA = (
    "briefing_answerable",
    "member_summary_answerable",
    "covoting_answerable",
    "pairwise2_answerable",
    "party_at_vote_control_answerable",
    "party_at_vote_switcher_answerable",
    "briefing_substantive_refusal_twin",
    "member_summary_substantive_refusal_twin",
    "covoting_substantive_refusal_twin",
    "pairwise2_substantive_refusal_twin",
    "party_at_vote_substantive_refusal_twin",
)


class TrainingTarget(AuthorityModel):
    schema_version: Literal["u8b-corrected-training-target/v1"] = (
        "u8b-corrected-training-target/v1"
    )
    stratum: str
    target_rows: int = Field(gt=0)
    authority_basis: str


def _training_targets() -> tuple[TrainingTarget, ...]:
    return (
        TrainingTarget(
            stratum="covoting_answerable",
            target_rows=300,
            authority_basis="150 ordinary answerables times two repetitions",
        ),
        TrainingTarget(
            stratum="covoting_crossbody_empty",
            target_rows=74,
            authority_basis="37 cross-body empty twins times two repetitions",
        ),
        TrainingTarget(
            stratum="covoting_refusal",
            target_rows=74,
            authority_basis="37 refusal twins times two repetitions",
        ),
        TrainingTarget(
            stratum="pairwise2_answerable",
            target_rows=300,
            authority_basis="150 answerables times two repetitions; twins are separate",
        ),
        TrainingTarget(
            stratum="pairwise2_refusal",
            target_rows=74,
            authority_basis="37 refusal twins times two repetitions",
        ),
        TrainingTarget(
            stratum="party_at_vote_control",
            target_rows=200,
            authority_basis="generator n=200 applied within the control stratum",
        ),
        TrainingTarget(
            stratum="party_at_vote_switcher",
            target_rows=200,
            authority_basis="generator n=200 applied within the switcher stratum",
        ),
        TrainingTarget(
            stratum="party_at_vote_refusal",
            target_rows=100,
            authority_basis="proportional twins over 400 answerables",
        ),
    )


class Round6IdentityCorrection(AuthorityModel):
    schema_version: Literal["u8b-round6-jsonl-identity-correction/v1"] = (
        "u8b-round6-jsonl-identity-correction/v1"
    )
    commit_sha: Literal[ROUND6_COMMIT_SHA] = ROUND6_COMMIT_SHA
    path: Literal[ROUND6_SNAPSHOT_PATH] = ROUND6_SNAPSHOT_PATH
    git_blob_sha256: Literal[
        "444b9dbe8323aea23158a8207a4a2f0eb4f350e7201235e31e7630c80331232b"
    ] = "444b9dbe8323aea23158a8207a4a2f0eb4f350e7201235e31e7630c80331232b"
    legacy_crlf_sha256: Literal[
        "05fad0ccb41ca3a9afbf2ce626768a4bc4b352ebceb1b5520046fc176da49078"
    ] = "05fad0ccb41ca3a9afbf2ce626768a4bc4b352ebceb1b5520046fc176da49078"
    canonical_jsonl_sha256: Literal[
        "de44de8d552b2a620775b4dfa0a4af8423a51e459e30dd82ffb3f1af049997f4"
    ] = "de44de8d552b2a620775b4dfa0a4af8423a51e459e30dd82ffb3f1af049997f4"
    difference: Literal["exact_lf_to_crlf_serialization"] = (
        "exact_lf_to_crlf_serialization"
    )
    semantic_identity_matches: Literal[True] = True
    selection_blocker: Literal[False] = False


class U8BFinalizationAuthority(AuthorityModel):
    schema_version: Literal["u8b-finalization-authority/v1"] = (
        "u8b-finalization-authority/v1"
    )
    authority_doc_path: Literal[AUTHORITY_DOC_PATH] = AUTHORITY_DOC_PATH
    authority_doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_blocker_path: Literal[PREDECESSOR_BLOCKER_PATH] = PREDECESSOR_BLOCKER_PATH
    predecessor_blocker_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_blocker_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corpus_authentication_path: Literal[CORPUS_AUTHENTICATION_PATH] = CORPUS_AUTHENTICATION_PATH
    corpus_authentication_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corpus_authentication_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    correction_is_append_only: Literal[True] = True
    historical_blocker_preserved: Literal[True] = True
    exposure_completeness_claim: Literal["complete_for_declared_materialized_sources"] = (
        "complete_for_declared_materialized_sources"
    )
    unrecorded_historical_exposure_not_ruled_out: Literal[True] = True
    hypothetical_unmaterialized_cases_required: Literal[False] = False
    declared_source_classes: tuple[str, ...] = (
        "authenticated_exported_training_conversations",
        "manifest_declared_local_historical_jsonl_conservative_exclusion_only",
        "complete_u3_candidate_ledger",
        "prospectively_committed_round6_intake_exposure_only",
    )
    strict_veto_axes: tuple[str, ...] = STRICT_VETO_AXES
    conditional_veto_axes: tuple[str, ...] = CONDITIONAL_VETO_AXES
    audit_only_axes: tuple[str, ...] = AUDIT_ONLY_AXES
    raw_rows_can_expand_exposure: Literal[True] = True
    raw_rows_can_authenticate_or_rescue_training_outcomes: Literal[False] = False
    round6_identity_correction: Round6IdentityCorrection
    training_targets: tuple[TrainingTarget, ...]
    excess_row_rule: Literal["sha256_prefix_minimum_within_stratum"] = (
        "sha256_prefix_minimum_within_stratum"
    )
    rejected_historical_rows_can_be_rescued: Literal[False] = False
    selection_seed: Literal[SELECTION_SEED] = SELECTION_SEED
    selection_congress: Literal["117"] = "117"
    selection_chamber: Literal["house"] = "house"
    selection_strata: tuple[str, ...] = SELECTION_STRATA
    selection_case_count: Literal[11] = 11
    round6_cases_can_enter_selection: Literal[False] = False
    seed_search_permitted: Literal[False] = False
    selection_requires_prospective_source_and_gold_freeze: Literal[True] = True
    corrected_regrade_attempted: Literal[False] = False
    selection_pool_generated: Literal[False] = False
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FROZEN_AUTHORITY/NO_OUTCOME"] = "FROZEN_AUTHORITY/NO_OUTCOME"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BFinalizationAuthority:
        if (
            self.strict_veto_axes != STRICT_VETO_AXES
            or self.conditional_veto_axes != CONDITIONAL_VETO_AXES
            or self.audit_only_axes != AUDIT_ONLY_AXES
            or self.selection_strata != SELECTION_STRATA
            or self.training_targets != _training_targets()
        ):
            raise ValueError("U8B successor authority differs from the frozen correction")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("U8B finalization authority digest differs")
        return self


def _git_blob(repo: Path, commit: str, path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{commit}:{path}"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ValueError(f"committed evidence unavailable: {commit}:{path}")
    return result.stdout


def _canonical_jsonl_hash(payload: bytes) -> str:
    digest = hashlib.sha256()
    for row_index, line in enumerate(payload.decode("utf-8").splitlines()):
        digest.update(canonical_json_bytes({"row_index": row_index, "row": json.loads(line)}))
    return digest.hexdigest()


def build_u8b_finalization_authority(repo: Path) -> U8BFinalizationAuthority:
    repo = repo.resolve()
    doc = (repo / AUTHORITY_DOC_PATH).read_bytes()
    predecessor = (repo / PREDECESSOR_BLOCKER_PATH).read_bytes()
    predecessor_payload = json.loads(predecessor)
    authentication = (repo / CORPUS_AUTHENTICATION_PATH).read_bytes()
    authentication_payload = json.loads(authentication)

    round6 = _git_blob(repo, ROUND6_COMMIT_SHA, ROUND6_SNAPSHOT_PATH)
    correction = Round6IdentityCorrection()
    if sha256_bytes(round6) != correction.git_blob_sha256:
        raise ValueError("Round-6 Git blob identity differs")
    if sha256_bytes(round6.replace(b"\n", b"\r\n")) != correction.legacy_crlf_sha256:
        raise ValueError("Round-6 CRLF identity differs")
    if _canonical_jsonl_hash(round6) != correction.canonical_jsonl_sha256:
        raise ValueError("Round-6 canonical JSONL identity differs")

    values = {
        "authority_doc_sha256": sha256_bytes(doc),
        "predecessor_blocker_file_sha256": sha256_bytes(predecessor),
        "predecessor_blocker_record_sha256": predecessor_payload["record_sha256"],
        "corpus_authentication_file_sha256": sha256_bytes(authentication),
        "corpus_authentication_record_sha256": authentication_payload["record_sha256"],
        "round6_identity_correction": correction,
        "training_targets": _training_targets(),
    }
    draft = U8BFinalizationAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BFinalizationAuthority(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_u8b_finalization_authority(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "AUDIT_ONLY_AXES",
    "CONDITIONAL_VETO_AXES",
    "SELECTION_SEED",
    "SELECTION_STRATA",
    "STRICT_VETO_AXES",
    "U8BFinalizationAuthority",
    "build_u8b_finalization_authority",
]
