"""Append-only authority correction for authenticating historical Round-5 SFT corpora."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write

PREDECESSOR_EVIDENCE_SHA256S = {
    "docs/plans/2026-07-16-u8b-corrected-corpus-reconstruction-method.md": (
        "bbab0f365ba12cf397e1c4b554ae81820f2531bfd688c85017b0fe2157ed62a9"
    ),
    "docs/plans/2026-07-16-u8b-checkpoint-selection-method.md": (
        "4cbb1e0763eb1e5a78f7d0461835794a53bd3373a9da1b096aa4c446d9f88e15"
    ),
    "docs/plans/2026-07-16-u8b-candidate-creation-prereg.md": (
        "ed26c7be9d5617fa6d12f037341f79bac48ac6f1e4b1e30119c993a0e96e3b07"
    ),
    "lab/qualification/specs/u8b_corrected_corpus_preflight.json": (
        "fa9f384f6a1872bf37c23d6872ab5c2b9e027cb3b611493933674fadeaba7ac5"
    ),
    "lab/qualification/specs/u8b_checkpoint_selection_preflight.json": (
        "b15bcd6d7dc8b28eba36aea7febd61fccf5e0976e74beb9d648b5f7c7692eaf0"
    ),
    "lab/qualification/specs/u8b_candidate_creation_prereg.json": (
        "b9289ea2d5104437a51f91fee4084cb70ff35b7845b9ace9936687822003c70f"
    ),
    "lab/qualification/specs/u8b_preflight_readiness.json": (
        "8a01e53170ffd11820bc69782f33acca8c401842446ef11cbfb4145b7c75b62c"
    ),
}

EVIDENCE_HIERARCHY = (
    "prospective_committed_manifest_and_historical_commit",
    "independent_reproduction_of_committed_datum_hash",
    "retrospective_message_and_file_hashes_are_derived_identifiers_only",
    "authenticated_exported_sft_conversation_is_the_training_object",
    "regrade_uses_authenticated_messages_and_independent_task_gold_authority",
    "insufficient_authenticated_content_requires_rejection_and_regeneration",
    "raw_trajectories_are_diagnostic_or_exclusion_only",
    "rejected_exposure_uses_complete_generator_population_or_conservative_superset",
    "unreconstructable_generator_support_is_fully_exposed",
)


class HistoricalCorpusAuthority(AuthorityModel):
    schema_version: Literal["u8b-historical-corpus-authority/v1"] = (
        "u8b-historical-corpus-authority/v1"
    )
    source_id: str
    manifest_path: str
    manifest_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corpus_path: str
    corpus_hash_datum_level: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_renderer: Literal["qwen3_5_disable_thinking"] = "qwen3_5_disable_thinking"
    expected_tokenizer_model: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    expected_tinker_version: Literal["0.22.7"] = "0.22.7"
    expected_tinker_cookbook_version: Literal["0.4.3"] = "0.4.3"
    generating_policy_kind: Literal["teacher", "self-distill"]
    generating_policy_identity: str
    manifest_binds_source_parameters: Literal[True] = True
    manifest_binds_module_hashes: Literal[True] = True
    datum_hash_reproduction_required: Literal[True] = True


HISTORICAL_CORPUS_AUTHORITIES = (
    HistoricalCorpusAuthority(
        source_id="r5teach0-covoting",
        manifest_path="lab/runs/corpus_manifest_r5teach0.json",
        manifest_commit_sha="4adac368f5f8285abaf36e05cd483f8b4a0308aa",
        manifest_sha256="1c3edf1e3dfdf7554dfb4e0def0ed19d87234be0d5a9efd863702276636c4242",
        corpus_path="lab/runs/corpus_r5teach0.jsonl",
        corpus_hash_datum_level="0ab82eabbc8c3551e535c66538a86d6ad166643e48d1f0023fbc6c964efe7c8b",
        generating_policy_kind="teacher",
        generating_policy_identity="claude-sonnet-4-6",
    ),
    HistoricalCorpusAuthority(
        source_id="r5teach2-covoting",
        manifest_path="lab/runs/corpus_manifest_r5teach2.json",
        manifest_commit_sha="273ac6e9bbbc65851832aaa4454508e11e3675e5",
        manifest_sha256="3ef3125e14ee0b91f56d76408d480f6dc5771ba18b43606a04d66eb2309124b9",
        corpus_path="lab/runs/corpus_r5teach2.jsonl",
        corpus_hash_datum_level="d81cd861c388aad04f9af63fa87df7ceecd91a76266a6f302c2a632f31a3109c",
        generating_policy_kind="teacher",
        generating_policy_identity="claude-sonnet-4-6",
    ),
    HistoricalCorpusAuthority(
        source_id="r5teach3-pairwise2",
        manifest_path="lab/runs/corpus_manifest_r5teach3.json",
        manifest_commit_sha="4adac368f5f8285abaf36e05cd483f8b4a0308aa",
        manifest_sha256="be761f455d75b8f6d1330f6858b53a6fdd66971dcad64c82a396d5f9cbe3be87",
        corpus_path="lab/runs/corpus_r5teach3.jsonl",
        corpus_hash_datum_level="2244351fa888ac44217a87fe6cc212392f9531e8dc8debd055caf4c1f2656803",
        generating_policy_kind="teacher",
        generating_policy_identity="claude-sonnet-4-6",
    ),
    HistoricalCorpusAuthority(
        source_id="r5dist0-party-at-vote",
        manifest_path="lab/runs/corpus_manifest_r5dist0.json",
        manifest_commit_sha="6346c39161ef0f317d51bdc43d3da7601f5312bb",
        manifest_sha256="bf0ce38825ff2eacf8e87eaa107b09671d770111a090f6be0b5ea9659cd38ad9",
        corpus_path="lab/runs/corpus_r5dist0.jsonl",
        corpus_hash_datum_level="f5343f175621265f2a36100c60d4e0d6463f6785fb9b0ad78ff691624bb6c0e1",
        generating_policy_kind="self-distill",
        generating_policy_identity="r4sft0-ep2",
    ),
)


class FrozenPredecessorEvidence(AuthorityModel):
    schema_version: Literal["u8b-frozen-predecessor-evidence/v1"] = (
        "u8b-frozen-predecessor-evidence/v1"
    )
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class U8BSourceAuthorityCorrection(AuthorityModel):
    schema_version: Literal["u8b-source-authority-correction/v1"] = (
        "u8b-source-authority-correction/v1"
    )
    phase: Literal["U8B-finalization-phase-1-source-authority"] = (
        "U8B-finalization-phase-1-source-authority"
    )
    correction_is_append_only: Literal[True] = True
    predecessor_meaning_unchanged: Literal[True] = True
    triggered_by: Literal["local_historical_raw_availability_failure"] = (
        "local_historical_raw_availability_failure"
    )
    before_training: Literal[True] = True
    before_provider_contact: Literal[True] = True
    before_candidate_creation: Literal[True] = True
    before_scientific_outcomes: Literal[True] = True
    predecessor_evidence: tuple[FrozenPredecessorEvidence, ...]
    historical_corpus_authority: tuple[HistoricalCorpusAuthority, ...]
    evidence_hierarchy: tuple[str, ...] = EVIDENCE_HIERARCHY
    training_object: Literal["authenticated_exported_sft_conversation"] = (
        "authenticated_exported_sft_conversation"
    )
    retrospective_hashes_are_contemporaneous: Literal[False] = False
    raw_trajectory_can_establish_eligibility: Literal[False] = False
    raw_trajectory_can_establish_correctness: Literal[False] = False
    raw_trajectory_can_establish_grounding: Literal[False] = False
    raw_trajectory_can_establish_non_exposure: Literal[False] = False
    raw_trajectory_may_expand_exposure: Literal[True] = True
    unknown_generator_support_is_fully_exposed: Literal[True] = True
    threat_model: Literal["accidental_corruption_or_substitution_honest_but_fallible"] = (
        "accidental_corruption_or_substitution_honest_but_fallible"
    )
    malicious_precommit_local_replacement_protected: Literal[False] = False
    corpus_authentication_attempted: Literal[False] = False
    corrected_regrade_attempted: Literal[False] = False
    candidate_created: Literal[False] = False
    u8b_complete: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["AUTHORITY_ONLY/NO_OUTCOME"] = "AUTHORITY_ONLY/NO_OUTCOME"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BSourceAuthorityCorrection:
        predecessor = tuple((item.path, item.sha256) for item in self.predecessor_evidence)
        if predecessor != tuple(PREDECESSOR_EVIDENCE_SHA256S.items()):
            raise ValueError("predecessor evidence inventory differs")
        if self.historical_corpus_authority != HISTORICAL_CORPUS_AUTHORITIES:
            raise ValueError("historical corpus authority inventory differs")
        if self.evidence_hierarchy != EVIDENCE_HIERARCHY:
            raise ValueError("source evidence hierarchy differs")
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("source authority correction digest differs")
        return self


def _committed_bytes(repo: Path, commit_sha: str, relative_path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{commit_sha}:{relative_path}"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ValueError(f"historical manifest is unavailable: {relative_path}")
    return result.stdout


def build_u8b_source_authority_correction(repo: Path) -> U8BSourceAuthorityCorrection:
    repo = repo.resolve()
    predecessor = []
    for relative_path, expected_sha256 in PREDECESSOR_EVIDENCE_SHA256S.items():
        payload = (repo / relative_path).read_bytes()
        if sha256_bytes(payload) != expected_sha256:
            raise ValueError(f"predecessor evidence bytes changed: {relative_path}")
        predecessor.append(FrozenPredecessorEvidence(path=relative_path, sha256=expected_sha256))
    for authority in HISTORICAL_CORPUS_AUTHORITIES:
        committed = _committed_bytes(repo, authority.manifest_commit_sha, authority.manifest_path)
        if sha256_bytes(committed) != authority.manifest_sha256:
            raise ValueError(f"historical manifest bytes differ: {authority.source_id}")
        working = (repo / authority.manifest_path).read_bytes()
        if json.loads(committed) != json.loads(working):
            raise ValueError(f"working historical manifest differs: {authority.source_id}")
        manifest = json.loads(committed)
        policy = manifest["generating_policy"]
        policy_identity = policy.get("model") or policy.get("adapter_id")
        if (
            manifest["corpus_hash_datum_level"] != authority.corpus_hash_datum_level
            or manifest["renderer"] != authority.expected_renderer
            or manifest["tokenizer_model"] != authority.expected_tokenizer_model
            or manifest["versions"]["tinker"] != authority.expected_tinker_version
            or manifest["versions"]["tinker_cookbook"] != authority.expected_tinker_cookbook_version
            or policy["kind"] != authority.generating_policy_kind
            or policy_identity != authority.generating_policy_identity
        ):
            raise ValueError(f"historical manifest semantics differ: {authority.source_id}")
    values = {
        "predecessor_evidence": tuple(predecessor),
        "historical_corpus_authority": HISTORICAL_CORPUS_AUTHORITIES,
    }
    draft = U8BSourceAuthorityCorrection.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BSourceAuthorityCorrection(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    correction = build_u8b_source_authority_correction(args.repo)
    atomic_write(args.output, canonical_json_bytes(correction))
    print(f"wrote {args.output}: {correction.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "EVIDENCE_HIERARCHY",
    "HISTORICAL_CORPUS_AUTHORITIES",
    "PREDECESSOR_EVIDENCE_SHA256S",
    "U8BSourceAuthorityCorrection",
    "build_u8b_source_authority_correction",
]
