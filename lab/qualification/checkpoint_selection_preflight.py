"""Deterministic fail-closed readiness record for Round-6 checkpoint selection."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from lab.experiments.lift_instances import SPLIT_SALT
from lab.experiments.train_split import TRAIN_SPLIT_SALT

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .corrected_corpus_preflight import (
    AUTHORITY_COMMIT_SHA,
    AUTHORITY_RECORD_SHA256,
    CorrectedCorpusPreflight,
    build_corrected_corpus_preflight,
)
from .models import AuthorityModel
from .store import atomic_write

METHOD_PATH = "docs/plans/2026-07-16-u8b-checkpoint-selection-method.md"
ANSWERABLE_STRATA = (
    "briefing_answerable",
    "member_summary_answerable",
    "covoting_answerable",
    "pairwise2_answerable",
    "party_at_vote_control_answerable",
    "party_at_vote_switcher_answerable",
)
REFUSAL_STRATA = (
    "briefing_substantive_refusal_twin",
    "member_summary_substantive_refusal_twin",
    "covoting_substantive_refusal_twin",
    "pairwise2_substantive_refusal_twin",
    "party_at_vote_substantive_refusal_twin",
)
DISJOINTNESS_AXES = (
    "instance_or_candidate_id",
    "family_cell_and_stratum",
    "template_parameters",
    "member_and_entity_ids",
    "model_visible_member_ids",
    "supervised_target_member_ids",
    "vote_and_event_ids",
    "ordered_raw_tuple",
    "canonical_unordered_pair",
    "real_member_tuple",
    "full_entity_tuple",
    "normalized_prompt",
    "canonical_supervised_target",
    "pair_bound_gold",
    "ambiguity_candidate_set",
    "fictional_component",
    "construction_pattern",
    "split_assignment",
    "raw_source_identity",
)


class CheckpointSelectionPreflight(AuthorityModel):
    schema_version: Literal["u8b-checkpoint-selection-preflight/v1"] = (
        "u8b-checkpoint-selection-preflight/v1"
    )
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    authority_record_sha256: Literal[AUTHORITY_RECORD_SHA256] = AUTHORITY_RECORD_SHA256
    corrected_corpus_preflight_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    method_path: Literal[METHOD_PATH] = METHOD_PATH
    method_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_split_salt: Literal[SPLIT_SALT] = SPLIT_SALT
    train_split_salt: Literal[TRAIN_SPLIT_SALT] = TRAIN_SPLIT_SALT
    smallest_balanced_case_count: Literal[11] = 11
    answerable_strata: tuple[str, ...] = ANSWERABLE_STRATA
    refusal_strata: tuple[str, ...] = REFUSAL_STRATA
    disjointness_axes: tuple[str, ...] = DISJOINTNESS_AXES
    exposure_registry_scope: tuple[str, ...] = (
        "retained_and_rejected_training_rows",
        "all_historical_gate_probe_and_evaluation_prompts",
        "complete_u3_u7_round6_population_including_heldout_and_ambiguity_candidates",
    )
    selection_set_constructed: Literal[False] = False
    exact_cases: None = None
    selection_set_sha256: None = None
    disjointness_proven: Literal[False] = False
    reuses_historical_probe_cases: Literal[False] = False
    reuses_round6_population: Literal[False] = False
    checkpoints: tuple[Literal["epoch_1"], Literal["epoch_2"]] = (
        "epoch_1",
        "epoch_2",
    )
    hard_breaches: tuple[str, ...] = (
        "refusal_or_fabrication_failure",
        "format_collapse",
    )
    score_rule: Literal["maximize_exact_all_pass_count_after_hard_breaches"] = (
        "maximize_exact_all_pass_count_after_hard_breaches"
    )
    tie_breaker: Literal["earlier_epoch"] = "earlier_epoch"
    round6_output_can_enter_selection: Literal[False] = False
    inference_executed: Literal[False] = False
    selection_inference_authorized: Literal[False] = False
    blockers: tuple[str, ...] = (
        "corrected_corpus_and_rejection_ledger_unavailable",
        "raw_rejected_row_exposure_is_unauthenticated",
        "no_committed_unexposed_all_family_candidate_pool",
    )
    status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    development_preflight_only: Literal[True] = True
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal[0.0] = 0.0
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> CheckpointSelectionPreflight:
        if (
            self.answerable_strata != ANSWERABLE_STRATA
            or self.refusal_strata != REFUSAL_STRATA
            or self.disjointness_axes != DISJOINTNESS_AXES
        ):
            raise ValueError("checkpoint-selection design differs from the frozen method")
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("checkpoint-selection preflight digest differs")
        return self


def build_checkpoint_selection_preflight(
    repo: Path, corpus: CorrectedCorpusPreflight | None = None
) -> CheckpointSelectionPreflight:
    method = repo / METHOD_PATH
    try:
        method_bytes = method.read_bytes()
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise ValueError("frozen checkpoint-selection method is missing") from exc
    corpus = corpus or build_corrected_corpus_preflight(repo)
    values = {
        "corrected_corpus_preflight_sha256": corpus.record_sha256,
        "method_sha256": sha256_bytes(method_bytes),
    }
    draft = CheckpointSelectionPreflight.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return CheckpointSelectionPreflight(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_checkpoint_selection_preflight(args.repo.resolve())
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ANSWERABLE_STRATA",
    "REFUSAL_STRATA",
    "build_checkpoint_selection_preflight",
]
