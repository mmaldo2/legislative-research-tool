"""Fail-closed U8B finalization stop record for the unavailable disjoint selection set."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import zipfile
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u3_successor import SuccessorCandidateLedger
from .u8b_corpus_authentication import U8BCorpusAuthentication

CORPUS_AUTHENTICATION_PATH = "lab/qualification/specs/u8b_corpus_authentication.json"
CORPUS_AUTHENTICATION_FILE_SHA256 = (
    "c03a23d60650c2891bae680ab5b156f332d52966f9ab9b5300eedaf09ae590e9"
)
CORPUS_AUTHENTICATION_RECORD_SHA256 = (
    "a36fcc9e641f98345002ab6e9d3494b7a0172855dd544a7a80e8d92443cbf1a0"
)
ROUND6_CANDIDATE_COMMIT_SHA = "90a97b952bff539facd5664f4227b2f20dc4a841"
ROUND6_MANIFEST_PATH = "lab/runs/round6_twin_intake_manifest.json"
ROUND6_SNAPSHOT_PATH = "lab/runs/round6_twin_intake_instances.jsonl"
U3_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip"
U3_BUNDLE_SHA256 = "211c083453ee0936f69f4f82ee8bd9ea7112f3c4a3e1720a365542da81e1dfbb"
U3_LEDGER_SHA256 = "5abba18f9141f1e644ace7a61d1cdfc94949089922e2a3ecc170fd7d9e025f9b"

FINALIZATION_BLOCKERS = (
    "round6_manifest_declares_crlf_snapshot_hash_instead_of_git_blob_hash",
    "exhaustive_historical_exposure_manifest_unavailable",
    "frozen_all_family_out_of_domain_candidate_and_gold_authority_unavailable",
    "u3_ledger_is_exposure_but_not_independent_same_domain_exhaustion_proof",
    "selection_disjointness_unprovable",
)

EXACT_MISSING_AUTHORITY = (
    "prospectively_committed_exhaustive_exposure_manifest_covering_training_rejections_historical_evaluations_and_u3_u7_round6",
    "prospectively_frozen_all_family_out_of_domain_candidate_and_gold_authority_including_party_spans",
    "corrected_round6_manifest_binding_to_git_blob_or_explicit_canonical_semantic_identity",
)


class Round6CandidatePopulation(AuthorityModel):
    schema_version: Literal["u8b-round6-candidate-population-observation/v1"] = (
        "u8b-round6-candidate-population-observation/v1"
    )
    commit_sha: Literal[ROUND6_CANDIDATE_COMMIT_SHA] = ROUND6_CANDIDATE_COMMIT_SHA
    manifest_path: Literal[ROUND6_MANIFEST_PATH] = ROUND6_MANIFEST_PATH
    snapshot_path: Literal[ROUND6_SNAPSHOT_PATH] = ROUND6_SNAPSHOT_PATH
    committed_manifest_sha256: Literal[
        "b6b4c801ee99d3d3874155743072fdf9aee3bff20b5f946c93d87e07e989ec82"
    ] = "b6b4c801ee99d3d3874155743072fdf9aee3bff20b5f946c93d87e07e989ec82"
    committed_snapshot_sha256: Literal[
        "444b9dbe8323aea23158a8207a4a2f0eb4f350e7201235e31e7630c80331232b"
    ] = "444b9dbe8323aea23158a8207a4a2f0eb4f350e7201235e31e7630c80331232b"
    declared_snapshot_sha256: Literal[
        "05fad0ccb41ca3a9afbf2ce626768a4bc4b352ebceb1b5520046fc176da49078"
    ] = "05fad0ccb41ca3a9afbf2ce626768a4bc4b352ebceb1b5520046fc176da49078"
    canonical_jsonl_sequence_sha256: Literal[
        "de44de8d552b2a620775b4dfa0a4af8423a51e459e30dd82ffb3f1af049997f4"
    ] = "de44de8d552b2a620775b4dfa0a4af8423a51e459e30dd82ffb3f1af049997f4"
    declared_snapshot_matches_git_blob: Literal[False] = False
    declared_snapshot_matches_git_blob_crlf_variant: Literal[True] = True
    byte_difference_is_exactly_lf_to_crlf: Literal[True] = True
    ambient_checkout_bytes_used: Literal[False] = False
    total_cases: Literal[193] = 193
    answerable_cases: Literal[157] = 157
    refusal_cases: Literal[36] = 36
    population_found: Literal[True] = True
    population_was_prospectively_committed: Literal[True] = True
    trained_round6_model_candidate_found: Literal[False] = False
    can_expand_exposure: Literal[True] = True
    can_establish_selection_eligibility: Literal[False] = False
    can_enter_selection_set: Literal[False] = False


class U3PairwisePopulation(AuthorityModel):
    schema_version: Literal["u8b-u3-pairwise-population-closure/v1"] = (
        "u8b-u3-pairwise-population-closure/v1"
    )
    bundle_path: Literal[U3_BUNDLE_PATH] = U3_BUNDLE_PATH
    bundle_sha256: Literal[U3_BUNDLE_SHA256] = U3_BUNDLE_SHA256
    candidate_ledger_sha256: Literal[U3_LEDGER_SHA256] = U3_LEDGER_SHA256
    candidate_ledger_record_sha256: Literal[
        "601d561676b7badcb9eb7a9c1d03a5b471dc12168772317e70d76afe05d2ec21"
    ] = "601d561676b7badcb9eb7a9c1d03a5b471dc12168772317e70d76afe05d2ec21"
    construction_universe_sha256: Literal[
        "7e1aeced975ae51925a293a9a9e2118ca5858c0da984ed1df767312a033002e9"
    ] = "7e1aeced975ae51925a293a9a9e2118ca5858c0da984ed1df767312a033002e9"
    selector: Literal["successor-eligible-roster-and-name-resolution/v2"] = (
        "successor-eligible-roster-and-name-resolution/v2"
    )
    selector_inputs: tuple[Literal["dev"], Literal["eval"]]
    answerable_pairs: Literal[53] = 53
    answerable_member_ids: Literal[106] = 106
    ambiguity_twins: Literal[10] = 10
    all_semantic_member_ids: Literal[112] = 112
    ledger_declares_complete_frozen_generator_population: Literal[True] = True
    independent_same_domain_exhaustion_proof_available: Literal[False] = False
    same_domain_pairwise_selection_support_remaining: None = None


class U8BPreflightFinalizationBlocker(AuthorityModel):
    schema_version: Literal["u8b-preflight-finalization-blocked/v1"] = (
        "u8b-preflight-finalization-blocked/v1"
    )
    source_authority_correction_commit_sha: Literal["9024a238a0db4da37e91fcb940d74267a1b92cd3"] = (
        "9024a238a0db4da37e91fcb940d74267a1b92cd3"
    )
    authority_correction_committed_before_outcomes: Literal[True] = True
    corpus_authentication_path: Literal[CORPUS_AUTHENTICATION_PATH] = CORPUS_AUTHENTICATION_PATH
    corpus_authentication_file_sha256: Literal[CORPUS_AUTHENTICATION_FILE_SHA256] = (
        CORPUS_AUTHENTICATION_FILE_SHA256
    )
    corpus_authentication_record_sha256: Literal[CORPUS_AUTHENTICATION_RECORD_SHA256] = (
        CORPUS_AUTHENTICATION_RECORD_SHA256
    )
    historical_corpora_authenticated: Literal[True] = True
    round6_candidate_population: Round6CandidatePopulation
    u3_pairwise_population: U3PairwisePopulation
    blockers: tuple[str, ...] = FINALIZATION_BLOCKERS
    exact_missing_authority: tuple[str, ...] = EXACT_MISSING_AUTHORITY
    stop_rule: Literal["selection_set_cannot_be_proven_disjoint"] = (
        "selection_set_cannot_be_proven_disjoint"
    )
    exact_selection_cases: None = None
    selection_set_sha256: None = None
    selection_disjointness_proven: Literal[False] = False
    corrected_regrade_attempted: Literal[False] = False
    corrected_counts: None = None
    exact_shortfalls: None = None
    corrected_corpus_portable_identity: None = None
    runtime_dependency_lock_sha256: None = None
    checkpoint_save_steps: None = None
    paid_authorization_packet_finalized: Literal[False] = False
    provider_calls: Literal[0] = 0
    tinker_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    inference_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    candidate_created: Literal[False] = False
    u8_complete: Literal[False] = False
    u8b_complete: Literal[False] = False
    u8c_authorized: Literal[False] = False
    u9_started: Literal[False] = False
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    status: Literal["DRAFT/BLOCKED/ANTI_LOOP_STOP"] = "DRAFT/BLOCKED/ANTI_LOOP_STOP"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BPreflightFinalizationBlocker:
        if self.blockers != FINALIZATION_BLOCKERS:
            raise ValueError("U8B finalization blocker inventory differs")
        if self.exact_missing_authority != EXACT_MISSING_AUTHORITY:
            raise ValueError("U8B exact missing-authority inventory differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("U8B finalization blocker digest differs")
        return self


def _committed_bytes(repo: Path, commit_sha: str, relative_path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{commit_sha}:{relative_path}"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ValueError(f"committed evidence unavailable: {commit_sha}:{relative_path}")
    return result.stdout


def _canonical_jsonl_sequence_hash(payload: bytes) -> str:
    digest = hashlib.sha256()
    for row_index, line in enumerate(payload.decode("utf-8").splitlines()):
        digest.update(canonical_json_bytes({"row_index": row_index, "row": json.loads(line)}))
    return digest.hexdigest()


def build_u8b_preflight_finalization_blocker(
    repo: Path,
) -> U8BPreflightFinalizationBlocker:
    repo = repo.resolve()
    authentication_bytes = (repo / CORPUS_AUTHENTICATION_PATH).read_bytes()
    if sha256_bytes(authentication_bytes) != CORPUS_AUTHENTICATION_FILE_SHA256:
        raise ValueError("corpus authentication record bytes differ")
    authentication = U8BCorpusAuthentication.model_validate_json(authentication_bytes)
    if authentication.record_sha256 != CORPUS_AUTHENTICATION_RECORD_SHA256:
        raise ValueError("corpus authentication self-hash differs")

    committed_manifest = _committed_bytes(repo, ROUND6_CANDIDATE_COMMIT_SHA, ROUND6_MANIFEST_PATH)
    committed_snapshot = _committed_bytes(repo, ROUND6_CANDIDATE_COMMIT_SHA, ROUND6_SNAPSHOT_PATH)
    manifest = json.loads(committed_manifest)
    templates = manifest["templates"]
    total = sum(item["instances"] for item in templates.values())
    answerable = sum(item["answerable"] for item in templates.values())
    refusals = sum(item["refusals"] for item in templates.values())
    declared_snapshot_sha256 = manifest["snapshot_sha256"]
    committed_snapshot_sha256 = sha256_bytes(committed_snapshot)
    if b"\r" in committed_snapshot:
        raise ValueError("Round-6 Git blob unexpectedly contains carriage returns")
    crlf_variant_sha256 = sha256_bytes(committed_snapshot.replace(b"\n", b"\r\n"))
    canonical_sequence_sha256 = _canonical_jsonl_sequence_hash(committed_snapshot)
    if (total, answerable, refusals) != (193, 157, 36):
        raise ValueError("Round-6 candidate population counts differ")
    if declared_snapshot_sha256 != crlf_variant_sha256:
        raise ValueError("Round-6 declared snapshot is not the exact Git-blob CRLF variant")
    round6 = Round6CandidatePopulation(
        committed_manifest_sha256=sha256_bytes(committed_manifest),
        committed_snapshot_sha256=committed_snapshot_sha256,
        declared_snapshot_sha256=declared_snapshot_sha256,
        canonical_jsonl_sequence_sha256=canonical_sequence_sha256,
    )

    bundle_bytes = (repo / U3_BUNDLE_PATH).read_bytes()
    if sha256_bytes(bundle_bytes) != U3_BUNDLE_SHA256:
        raise ValueError("U3 portable bundle bytes differ")
    member_name = f"sha256/{U3_LEDGER_SHA256[:2]}/{U3_LEDGER_SHA256}"
    with zipfile.ZipFile(repo / U3_BUNDLE_PATH) as archive:
        ledger_bytes = archive.read(member_name)
    if sha256_bytes(ledger_bytes) != U3_LEDGER_SHA256:
        raise ValueError("U3 candidate ledger bytes differ")
    ledger_model = SuccessorCandidateLedger.model_validate_json(ledger_bytes)
    ledger = ledger_model.model_dump(mode="json")
    answerable_rows = [
        item for item in ledger["candidates"] if item["construction_class"] == "answerable_pair"
    ]
    twin_rows = [
        item for item in ledger["candidates"] if item["construction_class"] == "ambiguity_twin"
    ]
    answerable_members = {member for item in answerable_rows for member in item["entity_tuple"]}
    semantic_members = set(answerable_members)
    semantic_members.update(
        member
        for item in ledger["candidates"]
        for group in item["semantic_members"]
        for member in group
    )
    closure = ledger["construction_universe_closure"]
    if (
        closure["selector"] != "successor-eligible-roster-and-name-resolution/v2"
        or closure["selector_inputs"] != ["dev", "eval"]
        or closure["tables"] != ["people", "vote_records"]
    ):
        raise ValueError("U3 pairwise construction-universe closure differs")
    if (
        len(answerable_rows),
        len(answerable_members),
        len(twin_rows),
        len(semantic_members),
    ) != (53, 106, 10, 112):
        raise ValueError("U3 complete pairwise population counts differ")
    u3 = U3PairwisePopulation(
        candidate_ledger_record_sha256=ledger["ledger_sha256"],
        construction_universe_sha256=closure["row_refs_sha256"],
        selector_inputs=tuple(closure["selector_inputs"]),
    )

    values = {"round6_candidate_population": round6, "u3_pairwise_population": u3}
    draft = U8BPreflightFinalizationBlocker.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BPreflightFinalizationBlocker(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_u8b_preflight_finalization_blocker(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "FINALIZATION_BLOCKERS",
    "U8BPreflightFinalizationBlocker",
    "build_u8b_preflight_finalization_blocker",
]
