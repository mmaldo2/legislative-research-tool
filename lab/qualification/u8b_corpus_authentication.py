"""Offline authentication of the intended historical Round-5 exported SFT corpora."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_source_authority_correction import (
    HISTORICAL_CORPUS_AUTHORITIES,
    U8BSourceAuthorityCorrection,
)

SOURCE_AUTHORITY_COMMIT_SHA = "9024a238a0db4da37e91fcb940d74267a1b92cd3"
SOURCE_AUTHORITY_PATH = "lab/qualification/specs/u8b_source_authority_correction.json"
SOURCE_AUTHORITY_FILE_SHA256 = "c520fe3b45bef9a918c77a0962c1ef6dd01a46941f44b2faa1476f7046848f8c"
SOURCE_AUTHORITY_RECORD_SHA256 = "5ef9f13b6bbaec4e185ddc3c1bb3ef30b10f4d59802ebd2a816c8b69d3096ed1"

EXPECTED_CORPUS_RESULTS = {
    "r5teach0-covoting": {
        "file_sha256": "0f8f205e4af74a970e3c1ad5c780159036db57cbaf12d4b1a7cd7f6b1238e26c",
        "file_size_bytes": 7_169_657,
        "row_count": 221,
        "message_count": 3_323,
        "canonical_row_sequence_sha256": (
            "ae17cf3f7b580e82eaf0e9adbb6be0bdac12a92c7a6b64b8cb4bd648a9a56763"
        ),
        "canonical_message_sequence_sha256": (
            "df1e4a5367afa565bd69b1746c7e92e80331019ba17eab67ee0f2824ba12d2cd"
        ),
        "n_tokens": 4_517_450,
        "historical_module_set_sha256": (
            "d0c79f74caf0661b521c30f300fd6b1bec4f32e75e119cbc7080a84446bb78f5"
        ),
    },
    "r5teach2-covoting": {
        "file_sha256": "3ffde79636fee89e19604c8eb47c4a4c7cd437aefdb46f87e696f30dc4c1567d",
        "file_size_bytes": 7_201_897,
        "row_count": 184,
        "message_count": 3_075,
        "canonical_row_sequence_sha256": (
            "edda9521bc313fe8f6e77678dc6d02ca55b598ae035a7ab3f7b17b576298eee5"
        ),
        "canonical_message_sequence_sha256": (
            "300486c26c9726f9c99acac0167f4da5f6c75b25eba2c6a915e8c445745ec3e5"
        ),
        "n_tokens": 4_490_586,
        "historical_module_set_sha256": (
            "d0c79f74caf0661b521c30f300fd6b1bec4f32e75e119cbc7080a84446bb78f5"
        ),
    },
    "r5teach3-pairwise2": {
        "file_sha256": "e512f224155ba1ae0ae24c878821771ecd8d55f6ea94d0d26d04c600d927a529",
        "file_size_bytes": 11_461_343,
        "row_count": 326,
        "message_count": 5_011,
        "canonical_row_sequence_sha256": (
            "6d7787cf430fc1aa9c56d07bb0788b0f06721101b923afdf0c4e6bef0483ee89"
        ),
        "canonical_message_sequence_sha256": (
            "d98c408fc079d6114735cbde424c12d4742e6f66660631f8a4cc6936bd461aba"
        ),
        "n_tokens": 7_113_111,
        "historical_module_set_sha256": (
            "d0c79f74caf0661b521c30f300fd6b1bec4f32e75e119cbc7080a84446bb78f5"
        ),
    },
    "r5dist0-party-at-vote": {
        "file_sha256": "2cb8292bb4ce87908c3078fad02ad6bfd9eaa661b4073548c217447ebce4722e",
        "file_size_bytes": 24_357_989,
        "row_count": 493,
        "message_count": 4_320,
        "canonical_row_sequence_sha256": (
            "6d94d3a0e4b73b4c5d4ca4277c3cf0f5fb7f859f5dca07be75edeb8eefeee0b5"
        ),
        "canonical_message_sequence_sha256": (
            "a00180d3953b1ec5a651fcdd39a53e06dbf35d9457ae7efb2b7ed74fd0afc527"
        ),
        "n_tokens": 9_516_575,
        "historical_module_set_sha256": (
            "6c0be8c687fdfab880533ebf7c0d98e6e6406077ae2e7411159274a04848684d"
        ),
    },
}


class CorpusDerivedIdentities(AuthorityModel):
    schema_version: Literal["u8b-retrospective-corpus-identities/v1"] = (
        "u8b-retrospective-corpus-identities/v1"
    )
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    file_size_bytes: int = Field(gt=0)
    row_count: int = Field(gt=0)
    message_count: int = Field(gt=0)
    canonical_row_sequence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    canonical_message_sequence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    retrospective_derived_identity: Literal[True] = True
    contemporaneously_committed_identity: Literal[False] = False


class AuthenticatedHistoricalCorpus(AuthorityModel):
    schema_version: Literal["u8b-authenticated-historical-corpus/v1"] = (
        "u8b-authenticated-historical-corpus/v1"
    )
    source_id: str
    manifest_path: str
    manifest_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corpus_path: str
    identities: CorpusDerivedIdentities
    n_datums: int = Field(gt=0)
    n_tokens: int = Field(gt=0)
    reproduced_datum_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    committed_datum_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    datum_hash_matches: Literal[True] = True
    renderer: Literal["qwen3_5_disable_thinking"] = "qwen3_5_disable_thinking"
    tokenizer_model: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    tokenizer_revision_prospectively_pinned: Literal[False] = False
    tinker_version: Literal["0.22.7"] = "0.22.7"
    tinker_cookbook_version: Literal["0.4.3"] = "0.4.3"
    historical_module_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    generating_policy_kind: Literal["teacher", "self-distill"]
    generating_policy_identity: str
    raw_trace_used_for_authentication: Literal[False] = False
    authenticated_training_object: Literal["exported_sft_conversation"] = (
        "exported_sft_conversation"
    )

    @model_validator(mode="after")
    def _hashes_match(self) -> AuthenticatedHistoricalCorpus:
        if self.reproduced_datum_hash != self.committed_datum_hash:
            raise ValueError("datum-level corpus hash mismatch")
        return self


class U8BCorpusAuthentication(AuthorityModel):
    schema_version: Literal["u8b-corpus-authentication/v1"] = "u8b-corpus-authentication/v1"
    source_authority_commit_sha: Literal[SOURCE_AUTHORITY_COMMIT_SHA] = SOURCE_AUTHORITY_COMMIT_SHA
    source_authority_path: Literal[SOURCE_AUTHORITY_PATH] = SOURCE_AUTHORITY_PATH
    source_authority_file_sha256: Literal[SOURCE_AUTHORITY_FILE_SHA256] = (
        SOURCE_AUTHORITY_FILE_SHA256
    )
    source_authority_record_sha256: Literal[SOURCE_AUTHORITY_RECORD_SHA256] = (
        SOURCE_AUTHORITY_RECORD_SHA256
    )
    authority_correction_committed_before_authentication: Literal[True] = True
    offline_mode_enforced: Literal[True] = True
    corpora: tuple[AuthenticatedHistoricalCorpus, ...]
    all_corpora_authenticated: Literal[True] = True
    unauthenticated_raw_trace_can_rescue_failure: Literal[False] = False
    corrected_regrade_attempted: Literal[False] = False
    provider_calls: Literal[0] = 0
    tinker_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    inference_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    candidate_created: Literal[False] = False
    u8b_complete: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    status: Literal["AUTHENTICATED/LOCAL_ONLY"] = "AUTHENTICATED/LOCAL_ONLY"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BCorpusAuthentication:
        authority_by_source = {item.source_id: item for item in HISTORICAL_CORPUS_AUTHORITIES}
        if tuple(item.source_id for item in self.corpora) != tuple(authority_by_source):
            raise ValueError("historical corpus authentication inventory differs")
        for item in self.corpora:
            authority = authority_by_source[item.source_id]
            expected = EXPECTED_CORPUS_RESULTS[item.source_id]
            observed = {
                "file_sha256": item.identities.file_sha256,
                "file_size_bytes": item.identities.file_size_bytes,
                "row_count": item.identities.row_count,
                "message_count": item.identities.message_count,
                "canonical_row_sequence_sha256": (item.identities.canonical_row_sequence_sha256),
                "canonical_message_sequence_sha256": (
                    item.identities.canonical_message_sequence_sha256
                ),
                "n_tokens": item.n_tokens,
                "historical_module_set_sha256": item.historical_module_set_sha256,
            }
            if observed != expected or item.n_datums != item.identities.row_count:
                raise ValueError(f"historical corpus result differs: {item.source_id}")
            if (
                item.manifest_path != authority.manifest_path
                or item.manifest_commit_sha != authority.manifest_commit_sha
                or item.manifest_sha256 != authority.manifest_sha256
                or item.corpus_path != authority.corpus_path
                or item.reproduced_datum_hash != authority.corpus_hash_datum_level
                or item.committed_datum_hash != authority.corpus_hash_datum_level
                or item.generating_policy_kind != authority.generating_policy_kind
                or item.generating_policy_identity != authority.generating_policy_identity
            ):
                raise ValueError(f"historical corpus authority differs: {item.source_id}")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("corpus authentication record digest differs")
        return self


def derive_corpus_identities(payload: bytes) -> CorpusDerivedIdentities:
    row_hash = hashlib.sha256()
    message_hash = hashlib.sha256()
    row_count = 0
    message_count = 0
    for row_index, line in enumerate(payload.decode("utf-8").splitlines()):
        row = json.loads(line)
        row_hash.update(canonical_json_bytes({"row_index": row_index, "row": row}))
        row_count += 1
        messages = row.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"corpus row {row_index} lacks authenticated messages")
        for message_index, message in enumerate(messages):
            message_hash.update(
                canonical_json_bytes(
                    {
                        "row_index": row_index,
                        "message_index": message_index,
                        "message": message,
                    }
                )
            )
            message_count += 1
    if row_count == 0:
        raise ValueError("historical corpus is empty")
    return CorpusDerivedIdentities(
        file_sha256=sha256_bytes(payload),
        file_size_bytes=len(payload),
        row_count=row_count,
        message_count=message_count,
        canonical_row_sequence_sha256=row_hash.hexdigest(),
        canonical_message_sequence_sha256=message_hash.hexdigest(),
    )


def hash_rendered_rows(
    rows: Iterable[Mapping[str, Any]],
    renderer: Callable[[Mapping[str, Any]], tuple[list[int], list[int]]],
) -> str:
    digest = hashlib.sha256()
    for row in rows:
        tokens, weights = renderer(row)
        digest.update(json.dumps([tokens, weights], separators=(",", ":")).encode())
    return digest.hexdigest()


def require_reproduced_hash(
    expected: str, observed: str, *, raw_trace_payload: bytes | None = None
) -> None:
    del raw_trace_payload
    if observed != expected:
        raise ValueError(
            f"datum-level corpus hash mismatch: expected {expected}, observed {observed}"
        )


def _committed_bytes(repo: Path, commit_sha: str, relative_path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{commit_sha}:{relative_path}"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ValueError(f"committed authority unavailable: {commit_sha}:{relative_path}")
    return result.stdout


def _materialize_historical_checkout(repo: Path, commit_sha: str, destination: Path) -> None:
    archive = subprocess.Popen(
        ["git", "archive", "--format=tar", commit_sha],
        cwd=repo,
        stdout=subprocess.PIPE,
    )
    if archive.stdout is None:
        archive.kill()
        raise ValueError(f"historical archive pipe unavailable: {commit_sha}")
    extract = subprocess.run(
        ["tar", "-xf", "-", "-C", str(destination)],
        stdin=archive.stdout,
        check=False,
        capture_output=True,
    )
    archive.stdout.close()
    archive_returncode = archive.wait()
    if archive_returncode != 0 or extract.returncode != 0:
        raise ValueError(f"historical checkout unavailable: {commit_sha}")


def _reproduce_datum_hash_offline(
    repo: Path,
    checkout: Path,
    manifest_path: str,
    corpus_path: Path,
    expected_sft_corpus_sha256: str,
) -> dict[str, Any]:
    helper = repo / "lab/qualification/historical_corpus_reproducer.py"
    environment = os.environ.copy()
    environment["HF_HUB_OFFLINE"] = "1"
    environment["TRANSFORMERS_OFFLINE"] = "1"
    environment["PYTHONWARNINGS"] = "ignore"
    result = subprocess.run(
        [
            sys.executable,
            "-P",
            str(helper),
            "--checkout",
            str(checkout),
            "--manifest",
            str(checkout / manifest_path),
            "--corpus",
            str(corpus_path),
        ],
        cwd=checkout,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr[-4_000:] if result.stderr else "unknown failure"
        raise ValueError(f"historical corpus reproduction failed: {detail}")
    payload = json.loads(result.stdout.splitlines()[-1])
    if payload["historical_sft_corpus_sha256"] != expected_sft_corpus_sha256:
        raise ValueError("executed historical renderer bytes differ")
    if not payload["offline_mode_enforced"] or not payload["outbound_socket_denial_enforced"]:
        raise ValueError("historical reproduction did not enforce the local-only boundary")
    return payload


def build_u8b_corpus_authentication(repo: Path) -> U8BCorpusAuthentication:
    repo = repo.resolve()
    correction_bytes = _committed_bytes(repo, SOURCE_AUTHORITY_COMMIT_SHA, SOURCE_AUTHORITY_PATH)
    if sha256_bytes(correction_bytes) != SOURCE_AUTHORITY_FILE_SHA256:
        raise ValueError("committed source authority file differs")
    correction = U8BSourceAuthorityCorrection.model_validate_json(correction_bytes)
    if correction.record_sha256 != SOURCE_AUTHORITY_RECORD_SHA256:
        raise ValueError("committed source authority record differs")

    results: list[AuthenticatedHistoricalCorpus] = []
    temporary_parent = repo / ".tmp"
    temporary_parent.mkdir(exist_ok=True)
    with ExitStack() as stack:
        checkouts: dict[str, Path] = {}
        for commit_sha in dict.fromkeys(
            item.manifest_commit_sha for item in HISTORICAL_CORPUS_AUTHORITIES
        ):
            checkout = Path(
                stack.enter_context(
                    tempfile.TemporaryDirectory(prefix="u8b-historical-", dir=temporary_parent)
                )
            )
            _materialize_historical_checkout(repo, commit_sha, checkout)
            checkouts[commit_sha] = checkout

        for authority in HISTORICAL_CORPUS_AUTHORITIES:
            manifest_bytes = _committed_bytes(
                repo, authority.manifest_commit_sha, authority.manifest_path
            )
            if sha256_bytes(manifest_bytes) != authority.manifest_sha256:
                raise ValueError(f"historical manifest substitution: {authority.source_id}")
            checkout = checkouts[authority.manifest_commit_sha]
            (checkout / authority.manifest_path).write_bytes(manifest_bytes)
            manifest = json.loads(manifest_bytes)
            module_hashes = manifest["module_hashes"]
            for module_path, expected_sha256 in module_hashes.items():
                repository_module_path = f"lab/{module_path}"
                module_bytes = _committed_bytes(
                    repo, authority.manifest_commit_sha, repository_module_path
                )
                if sha256_bytes(module_bytes) != expected_sha256:
                    raise ValueError(
                        "historical module substitution: "
                        f"{authority.source_id}:{repository_module_path}"
                    )
                historical_module_path = checkout / repository_module_path
                historical_module_path.parent.mkdir(parents=True, exist_ok=True)
                historical_module_path.write_bytes(module_bytes)

            corpus_path = repo / authority.corpus_path
            corpus_bytes = corpus_path.read_bytes()
            identities = derive_corpus_identities(corpus_bytes)
            meta = _reproduce_datum_hash_offline(
                repo,
                checkout,
                authority.manifest_path,
                corpus_path,
                manifest["module_hashes"]["experiments/sft_corpus.py"],
            )
            observed = str(meta["corpus_hash"])
            require_reproduced_hash(authority.corpus_hash_datum_level, observed)
            policy = manifest["generating_policy"]
            policy_identity = policy.get("model") or policy.get("adapter_id")
            results.append(
                AuthenticatedHistoricalCorpus(
                    source_id=authority.source_id,
                    manifest_path=authority.manifest_path,
                    manifest_commit_sha=authority.manifest_commit_sha,
                    manifest_sha256=authority.manifest_sha256,
                    corpus_path=authority.corpus_path,
                    identities=identities,
                    n_datums=int(meta["n_datums"]),
                    n_tokens=int(meta["n_tokens"]),
                    reproduced_datum_hash=observed,
                    committed_datum_hash=authority.corpus_hash_datum_level,
                    historical_module_set_sha256=sha256_digest(module_hashes),
                    generating_policy_kind=policy["kind"],
                    generating_policy_identity=policy_identity,
                )
            )

    if importlib.metadata.version("tinker") != "0.22.7":
        raise ValueError("local tinker version differs from historical manifest")
    if importlib.metadata.version("tinker-cookbook") != "0.4.3":
        raise ValueError("local tinker-cookbook version differs from historical manifest")

    values = {"corpora": tuple(results)}
    draft = U8BCorpusAuthentication.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BCorpusAuthentication(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_u8b_corpus_authentication(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "U8BCorpusAuthentication",
    "build_u8b_corpus_authentication",
    "derive_corpus_identities",
    "hash_rendered_rows",
    "require_reproduced_hash",
]
