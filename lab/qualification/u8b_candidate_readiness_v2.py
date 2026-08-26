"""Prospective, zero-call U8B candidate-construction readiness authority.

This module freezes the inputs and gates for a future authorized build.  It does not
generate top-ups, contact Tinker, run a model, or train a candidate.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import sys
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_party_training_stratum_correction import load_verified_successor

SPEC_PATH = "lab/qualification/specs/u8b_candidate_readiness_v2_prereg.json"
DOC_PATH = "docs/plans/2026-07-18-u8b-candidate-readiness-v2-prereg.md"
MODULE_PATH = "lab/qualification/u8b_candidate_readiness_v2.py"
SELECTION_PATH = "lab/qualification/specs/u8b_checkpoint_selection_v3_finalized.json"
SELECTION_ARCHIVE_PATH = "lab/qualification/portable/u8b_checkpoint_selection_v3.zip"
PARTY_RECORD_PATH = "lab/qualification/specs/u8b_party_training_stratum_successor.json"
PARTY_CORPUS_PATH = "lab/runs/corpus_u8b_corrected_v2.jsonl"
PARTY_ARCHIVE_PATH = "lab/qualification/portable/u8b_party_training_stratum_correction_v1.zip"
TOPUP_FREEZE_PATH = "lab/qualification/specs/u8b_topup_identity_freeze.json"
TOPUP_VERIFICATION_PATH = (
    "lab/qualification/specs/u8b_topup_identity_freeze_verification.json"
)

SELECTION_BYTES_SHA256 = "8adc3db0cc37e221fa1056c82d90bc610cc5f60e8622b4b9ce28c0211c3b9d8b"
SELECTION_RECORD_SHA256 = "841d35cf3a341f62b9c300821de1344a906c7221205e015b25190a5e4195206e"
SELECTION_CASES_SHA256 = "683e7dd98633feb52b8dbc75ca34b2fbddf38833a64483c327bb250cb0e4a1cb"
SELECTION_ARCHIVE_SHA256 = "8e61d6a85728aab7db17e815913ab1513038994515f14ad727b437c4069bfa71"

ROUND4 = (
    ("lab/runs/corpus_r4teach0.jsonl", "e2bdfc6fbafc1d3217bfdeefd09d37fc2336c7c9637945602225ec235de75a9c", 443, 11_086_162),
    ("lab/runs/corpus_r4teach1.jsonl", "0bef2b1076550e84ab6148f3344146a1d15f4d877ccfaba98483810ee5bbd699", 250, 743_960),
)

SHORTFALLS = (
    ("covoting_answerable", 6, "claude-sonnet-4-6"),
    ("covoting_crossbody_empty", 74, "claude-sonnet-4-6"),
    ("pairwise2_answerable", 38, "claude-sonnet-4-6"),
    ("pairwise2_refusal", 10, "claude-sonnet-4-6"),
    ("party_at_vote_control", 20, "r4sft0-ep2"),
    ("party_at_vote_switcher", 11, "r4sft0-ep2"),
    ("party_at_vote_refusal", 3, "r4sft0-ep2"),
)

RUNTIME_FILES = (
    ("pyproject.toml", "b804bf7fb2806c357ab07f5e4a75563407bcefffc14513c987d925eee1ff9358"),
    ("uv.lock", "4b73040f547c3fc20d34f7b9c26033c0c841603213a88093ed4a62572e90ff84"),
    ("lab/experiments/requirements-tinker.txt", "2e88db2df37e5e08a3d8d726decd0c9930c189a347779ed30a806b14b88e74da"),
    ("lab/experiments/tinker_runs.py", "7388eaaf7573121360b98e47a561d906aa95aec329cd5d6a03f34cee34e0593d"),
)

RUNTIME_DISTRIBUTIONS = (
    ("tinker", "0.22.7", "f7b8b6936b24492d249fe98a0ee0c2170ab5d9c3612f3e6fc28f98111a54f1d4", "d16e98506c0fd7762b2a829d08357c762da14c110f2129ea4dac34c442d0e6e9", 179),
    ("tinker-cookbook", "0.4.3", "e0a15179d1c8a69ab6def175576e30e5bfc0376fc0378355ebf8223979aa2a75", "03e503636c63a474a02e0b95d950c708b1090952d4947ac91566a6bc9f9b6c94", 279),
    ("pydantic", "2.13.4", "d0cbe0f34b294885175920bc8f2ece0b3ed6d9874347dc9cfb2caf4931329272", "cb59f763ea1754330b6ece48a37691c8d8c3c1d21949fc9dfc552a641172952a", 113),
    ("psycopg2-binary", "2.9.12", "09effd4cf7cb8d728a863b6f8672490300042dcd540873fbdc70f10a61c2ec2e", "5b1af04d9df488fc11e5fe220c80d7594800f563f45c9dae7f5c5ee4fbc17bc7", 23),
)


class BoundFile(AuthorityModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rows: int | None = Field(default=None, ge=0)
    n_tokens: int | None = Field(default=None, ge=0)


class Shortfall(AuthorityModel):
    stratum: str
    rows: int = Field(gt=0)
    generating_policy: str


class RuntimeDistribution(AuthorityModel):
    name: str
    version: str
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    installed_files_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    installed_file_count: int = Field(gt=0)


class CostCategory(AuthorityModel):
    category: str
    projected_calls: int | None = Field(default=None, ge=1)
    projected_cost_usd: str | None = None
    proposed_hard_cap_usd: str | None = None
    authorized: Literal[False] = False
    executed: Literal[False] = False


class U8BCandidateReadinessV2(AuthorityModel):
    schema_version: Literal["u8b-candidate-readiness-prereg/v2"] = "u8b-candidate-readiness-prereg/v2"
    selection: BoundFile
    selection_record_sha256: Literal[SELECTION_RECORD_SHA256] = SELECTION_RECORD_SHA256
    selection_cases_sha256: Literal[SELECTION_CASES_SHA256] = SELECTION_CASES_SHA256
    selection_archive: BoundFile
    round4_corpora: tuple[BoundFile, BoundFile]
    party_successor_record: BoundFile
    party_successor_identity_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    party_successor_corpus: BoundFile
    party_successor_archive: BoundFile
    expected_party_successor_rows: Literal[1160] = 1160
    expected_party_successor_n_tokens: Literal[25020788] = 25020788
    expected_party_future_topups: Literal[162] = 162
    pretopup_training_rows: Literal[1853] = 1853
    pretopup_training_tokens: Literal[36850910] = 36_850_910
    topup_token_headroom: Literal[7925209] = 7_925_209
    topup_identity_freeze_path: Literal[TOPUP_FREEZE_PATH] = TOPUP_FREEZE_PATH
    topup_verification_path: Literal[TOPUP_VERIFICATION_PATH] = TOPUP_VERIFICATION_PATH
    topup_identity_freeze_must_predate_calls: Literal[True] = True
    topup_selection_veto_axes_must_be_recomputed: Literal[True] = True
    topup_identity_freeze_present: Literal[False] = False
    topup_overlap_verifier_implemented: Literal[False] = False
    topup_policy_implementation_bound: Literal[False] = False
    party_self_distill_adapter_lineage_bound: Literal[False] = False
    exact_final_token_count_available: Literal[False] = False
    final_ordered_manifest_bound: Literal[False] = False
    exact_training_invocation_bound: Literal[False] = False
    shortfalls: tuple[Shortfall, ...]
    final_training_rows: Literal[2015] = 2015
    base_model: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    epochs: Literal[2] = 2
    lora_rank: Literal[32] = 32
    batch_size: Literal[16] = 16
    batching: Literal["family_blocked_non_interleaved"] = "family_blocked_non_interleaved"
    optimizer: Literal["Adam"] = "Adam"
    loss_fn: Literal["cross_entropy"] = "cross_entropy"
    learning_rate_decimal: Literal["0.0004905250962784578"] = "0.0004905250962784578"
    optimizer_batches_per_epoch: Literal[126] = 126
    final_batch_rows: Literal[15] = 15
    checkpoint_steps: tuple[Literal[126], Literal[252]] = (126, 252)
    train_price_usd_per_million_tokens: Literal["0.67000000"] = "0.67000000"
    training_hard_cap_usd: Literal["60.00000000"] = "60.00000000"
    maximum_final_corpus_tokens: Literal[44776119] = 44_776_119
    python_version: Literal["3.14.3"] = "3.14.3"
    platform_identity: Literal["Windows-11-10.0.26200-SP0"] = "Windows-11-10.0.26200-SP0"
    runtime_files: tuple[BoundFile, ...]
    runtime_distributions: tuple[RuntimeDistribution, ...]
    authority_sources: tuple[BoundFile, BoundFile]
    cost_categories: tuple[CostCategory, ...]
    blockers: tuple[str, ...] = (
        "topup_identity_freeze_and_independent_overlap_verification_missing",
        "exact_topup_policy_prompt_tool_sampling_retry_and_exclusion_contract_missing",
        "party_self_distill_adapter_lineage_missing",
        "exact_topup_and_final_corpus_token_count_missing",
        "exact_final_ordered_manifest_and_batch_sequence_missing",
        "exact_training_entrypoint_arguments_and_receipt_contract_missing",
        "category_specific_external_authorizations_missing",
        "checkpoint_archive_price_and_size_cap_missing",
    )
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    shortfall_generation_authorized: Literal[False] = False
    training_authorized: Literal[False] = False
    candidate_created: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    status: Literal["PREREGISTERED/INPUTS_PENDING/NO_EXTERNAL_CALLS"] = "PREREGISTERED/INPUTS_PENDING/NO_EXTERNAL_CALLS"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "U8BCandidateReadinessV2":
        if tuple((x.path, x.sha256, x.rows, x.n_tokens) for x in self.round4_corpora) != ROUND4:
            raise ValueError("Round-4 corpus bindings differ")
        if tuple((x.stratum, x.rows, x.generating_policy) for x in self.shortfalls) != SHORTFALLS:
            raise ValueError("top-up shortfalls differ")
        if sum(x.rows for x in self.shortfalls) != self.expected_party_future_topups:
            raise ValueError("top-up accounting differs")
        if tuple((x.path, x.sha256) for x in self.runtime_files) != RUNTIME_FILES:
            raise ValueError("runtime file closure differs")
        if tuple(
            (
                x.name,
                x.version,
                x.record_sha256,
                x.installed_files_sha256,
                x.installed_file_count,
            )
            for x in self.runtime_distributions
        ) != RUNTIME_DISTRIBUTIONS:
            raise ValueError("runtime distribution closure differs")
        if self.cost_categories != _cost_categories():
            raise ValueError("cost category content or order differs")
        if tuple(item.path for item in self.authority_sources) != (DOC_PATH, MODULE_PATH):
            raise ValueError("readiness authority source paths differ")
        if (
            self.party_successor_record.path != PARTY_RECORD_PATH
            or self.party_successor_corpus.path != PARTY_CORPUS_PATH
            or self.party_successor_archive.path != PARTY_ARCHIVE_PATH
        ):
            raise ValueError("party successor paths differ")
        if self.pretopup_training_rows + sum(x.rows for x in self.shortfalls) != self.final_training_rows:
            raise ValueError("final training row accounting differs")
        if self.pretopup_training_tokens + self.topup_token_headroom != self.maximum_final_corpus_tokens:
            raise ValueError("training token headroom accounting differs")
        if self.record_sha256 != sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"})):
            raise ValueError("readiness authority digest differs")
        return self


def _cost_categories() -> tuple[CostCategory, ...]:
    return (
        CostCategory(
            category="corpus_shortfall_regeneration",
            projected_cost_usd="46.67504000",
            proposed_hard_cap_usd="60.00000000",
        ),
        CostCategory(category="two_epoch_training_run", projected_calls=1, proposed_hard_cap_usd="60.00000000"),
        CostCategory(category="checkpoint_archive_acquisition_and_retention", projected_calls=2),
        CostCategory(category="checkpoint_selection_inference", projected_calls=22, projected_cost_usd="0.91548820", proposed_hard_cap_usd="2.80429600"),
        CostCategory(category="endpoint_introspection_and_invalid_path_testing", projected_calls=3, projected_cost_usd="0.00000463", proposed_hard_cap_usd="0.00100000"),
        CostCategory(category="behavioral_identity_canary_calls", projected_calls=48, projected_cost_usd="1.99742880", proposed_hard_cap_usd="6.11846400"),
    )


def _runtime_distribution(name: str) -> RuntimeDistribution:
    dist = importlib.metadata.distribution(name)
    record = (dist.read_text("RECORD") or "").encode()
    installed_files = []
    for item in sorted(dist.files or (), key=lambda value: str(value).replace("\\", "/")):
        path = Path(dist.locate_file(item))
        if not path.is_file():
            raise ValueError(f"runtime distribution file is unavailable: {name}:{item}")
        installed_files.append({
            "path": str(item).replace("\\", "/"),
            "sha256": sha256_bytes(path.read_bytes()),
        })
    return RuntimeDistribution(
        name=name,
        version=dist.version,
        record_sha256=sha256_bytes(record),
        installed_files_sha256=sha256_bytes(canonical_json_bytes(installed_files)),
        installed_file_count=len(installed_files),
    )


def build_prereg(repo: Path) -> U8BCandidateReadinessV2:
    repo = repo.resolve()
    selection_bytes = (repo / SELECTION_PATH).read_bytes()
    if sha256_bytes(selection_bytes) != SELECTION_BYTES_SHA256:
        raise ValueError("v3 selection bytes differ")
    selection = json.loads(selection_bytes)
    if selection.get("record_sha256") != SELECTION_RECORD_SHA256 or selection.get("selected_cases_sha256") != SELECTION_CASES_SHA256:
        raise ValueError("v3 selection identity differs")
    if sha256_bytes((repo / SELECTION_ARCHIVE_PATH).read_bytes()) != SELECTION_ARCHIVE_SHA256:
        raise ValueError("v3 selection archive differs")
    round4 = []
    for path, digest, rows, tokens in ROUND4:
        payload = (repo / path).read_bytes()
        parsed = [json.loads(line) for line in payload.splitlines()]
        if sha256_bytes(payload) != digest or len(parsed) != rows or sum(int(x["n_tokens"]) for x in parsed) != tokens:
            raise ValueError(f"Round-4 corpus differs: {path}")
        round4.append(BoundFile(path=path, sha256=digest, rows=rows, n_tokens=tokens))
    party = load_verified_successor(repo)
    party_record_bytes = (repo / PARTY_RECORD_PATH).read_bytes()
    party_corpus_bytes = (repo / PARTY_CORPUS_PATH).read_bytes()
    party_archive_bytes = (repo / PARTY_ARCHIVE_PATH).read_bytes()
    if (
        party.successor_rows != 1160
        or party.successor_n_tokens != 25_020_788
        or party.total_future_topup_rows != 162
    ):
        raise ValueError("verified party successor accounting differs")
    runtime_files = []
    for path, digest in RUNTIME_FILES:
        if sha256_bytes((repo / path).read_bytes()) != digest:
            raise ValueError(f"runtime file differs: {path}")
        runtime_files.append(BoundFile(path=path, sha256=digest))
    values = {
        "selection": BoundFile(path=SELECTION_PATH, sha256=SELECTION_BYTES_SHA256),
        "selection_archive": BoundFile(path=SELECTION_ARCHIVE_PATH, sha256=SELECTION_ARCHIVE_SHA256),
        "round4_corpora": tuple(round4),
        "party_successor_record": BoundFile(
            path=PARTY_RECORD_PATH,
            sha256=sha256_bytes(party_record_bytes),
            rows=party.successor_rows,
            n_tokens=party.successor_n_tokens,
        ),
        "party_successor_identity_sha256": party.record_sha256,
        "party_successor_corpus": BoundFile(
            path=PARTY_CORPUS_PATH,
            sha256=sha256_bytes(party_corpus_bytes),
            rows=party.successor_rows,
            n_tokens=party.successor_n_tokens,
        ),
        "party_successor_archive": BoundFile(
            path=PARTY_ARCHIVE_PATH,
            sha256=sha256_bytes(party_archive_bytes),
        ),
        "shortfalls": tuple(Shortfall(stratum=s, rows=n, generating_policy=p) for s, n, p in SHORTFALLS),
        "runtime_files": tuple(runtime_files),
        "runtime_distributions": tuple(
            _runtime_distribution(item[0]) for item in RUNTIME_DISTRIBUTIONS
        ),
        "authority_sources": (
            BoundFile(path=DOC_PATH, sha256=sha256_bytes((repo / DOC_PATH).read_bytes())),
            BoundFile(path=MODULE_PATH, sha256=sha256_bytes((repo / MODULE_PATH).read_bytes())),
        ),
        "cost_categories": _cost_categories(),
        "python_version": sys.version.split()[0],
        "platform_identity": platform.platform(),
    }
    draft = U8BCandidateReadinessV2.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BCandidateReadinessV2(**payload, record_sha256=sha256_digest(payload))


def load_prereg(repo: Path) -> U8BCandidateReadinessV2:
    payload = (repo / SPEC_PATH).read_bytes()
    record = U8BCandidateReadinessV2.model_validate_json(payload)
    if payload != canonical_json_bytes(record) or record != build_prereg(repo):
        raise ValueError("stored readiness authority differs")
    return record


def verify_inputs_ready(repo: Path) -> U8BCandidateReadinessV2:
    """Fail closed until an append-only top-up selector supplies independent proof."""
    repo = repo.resolve()
    prereg = load_prereg(repo)
    load_verified_successor(repo)
    raise ValueError(
        "top-up identity freeze and independent overlap verifier are not implemented; "
        "no provider call is authorized"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path(SPEC_PATH))
    args = parser.parse_args()
    record = build_prereg(args.repo.resolve())
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["SPEC_PATH", "U8BCandidateReadinessV2", "build_prereg", "load_prereg", "verify_inputs_ready"]
