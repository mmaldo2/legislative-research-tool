"""Append-only successor freeze for the failed U8B Gate 2 launch.

No function in this module calls a provider. The failed authority and journal stay
immutable; one exposed identity is retired, one outcome-blind replacement is selected
from the committed complete universe, and fresh authorization is required.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .models import AuthorityModel
from .store import atomic_write
from .u8b_gate2_execution import (
    AUTHORITY_PATH as PARENT_AUTHORITY_PATH,
)
from .u8b_gate2_execution import (
    FREEZE_ARCHIVE_PATH as PARENT_ARCHIVE_PATH,
)
from .u8b_gate2_execution import (
    Gate2ExecutionAuthority,
    Gate2ScheduleItem,
    build_execution_schedule,
)
from .u8b_gate2_runtime import _journal_records_from_bytes
from .u8b_selection_algorithm import ExposureIndex, SelectionCandidate, evaluate_candidate
from .u8b_topup_selection import TopupDecision, _selection_key

DOC_PATH = "docs/plans/2026-07-19-u8b-gate2-successor-repair.md"
MODULE_PATH = "lab/qualification/u8b_gate2_successor.py"
AUTHORITY_PATH = "lab/qualification/specs/u8b_gate2_successor_authority.json"
FREEZE_PATH = "lab/qualification/specs/u8b_gate2_successor_identity_freeze.json"
ARCHIVE_PATH = "lab/qualification/portable/u8b_gate2_successor_identity_freeze_v1.zip"
PARENT_JOURNAL_PATH = "lab/runs/u8b_gate2_topup_v1/journal.jsonl"
PARENT_AUTHORITY_COMMIT = "c76fe4f90b7db5cb6fccfe36ee56195055387bb2"
PARENT_AUTHORITY_RECORD_SHA256 = "9fc015aa2c8f7c80406f7bd33cf26eae7a85c2a0d65fdfeb9d7cca06df13ccbe"
PARENT_INCIDENT_COMMIT = "3a304aac254602718380c3b9f50f8594440e7560"
PARENT_JOURNAL_SHA256 = "6e00393736fee9488682edd5f20d751de01a26692c41b3881109ae7570d1593f"
PARENT_LAST_RECORD_SHA256 = "464d8a69a9751721926c5d34cfd37022a1c7790e310766712a850fcd4598851c"
EXPOSED_ID = "458e89a202d162ebd1c641c6f8f8497d3c4e4a965b2d247f71b433193d60ac5a"
REPLACEMENT_ID = "aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e"
REPLACEMENT_POOL_ROWS = 110
ALGORITHM = "eligible_same_stratum_unselected_strict_retained_exposure_hash_min/v1"
IMPLEMENTATION_PATHS = (
    DOC_PATH,
    MODULE_PATH,
    "lab/qualification/u8b_gate2_runtime.py",
    "lab/solvers.py",
    "tests/test_lab/test_agent_sdk_backend.py",
    "tests/test_lab/test_qualification_u8b_gate2_runtime.py",
    "tests/test_lab/test_qualification_u8b_gate2_successor.py",
)


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def _commit(repo: Path, ref: str) -> str:
    value = _git(repo, "rev-parse", f"{ref}^{{commit}}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("invalid commit identity")
    return value


def _ancestor(repo: Path, earlier: str, later: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", earlier, later],
        capture_output=True,
    )
    if result.returncode or earlier == later:
        raise ValueError(f"required commit ordering absent: {earlier} -> {later}")


def _at_commit(repo: Path, commit: str, path: str) -> bytes:
    payload = _git(repo, "show", f"{commit}:{path}")
    if (repo / path).read_bytes() != payload:
        raise ValueError(f"{path} differs from {commit}")
    return payload


@dataclass(frozen=True)
class SuccessorSelection:
    candidates: tuple[SelectionCandidate, ...]
    replacement: SelectionCandidate
    pool_rows: int
    payload: bytes


def _candidate_rows(payload: bytes) -> tuple[SelectionCandidate, ...]:
    if not payload or not payload.endswith(b"\n"):
        raise ValueError("candidate JSONL is empty or torn")
    return tuple(SelectionCandidate.model_validate_json(line) for line in payload.splitlines())


def _index(retained: tuple[SelectionCandidate, ...]) -> ExposureIndex:
    v = {name: set() for name in ExposureIndex.model_fields if name != "schema_version"}
    for c in retained:
        v["training_target_members"].update(c.supervised_target_member_ids)
        v["candidate_ids"].add(c.candidate_id)
        v["normalized_prompts"].add(" ".join(c.prompt.split()).casefold())
        v["semantic_entity_tuples"].add(
            json.dumps(c.semantic_entity_tuple, ensure_ascii=False, separators=(",", ":"))
        )
        if c.pair_bound_gold_sha256:
            v["pair_bound_gold_sha256"].add(c.pair_bound_gold_sha256)
        v["ambiguity_candidate_ids"].update(c.ambiguity_candidate_ids)
        v["fictional_components"].update(c.fictional_components)
        v["task_specific_target_event_ids"].update(c.task_specific_target_event_ids)
        if c.refusal_target_identity:
            v["refusal_target_identities"].add(c.refusal_target_identity)
    return ExposureIndex(**v)


def build_successor_selection(repo: Path) -> SuccessorSelection:
    with zipfile.ZipFile(repo.resolve() / PARENT_ARCHIVE_PATH) as archive:
        selected = list(_candidate_rows(archive.read("selected_identities.jsonl")))
        decisions = tuple(
            TopupDecision.model_validate_json(line)
            for line in archive.read("decisions.jsonl").splitlines()
        )
    if len(selected) != 162 or selected[0].candidate_id != EXPOSED_ID:
        raise ValueError("parent exposed identity differs")
    retained = tuple(selected[1:])
    selected_ids = {c.candidate_id for c in selected}
    index = _index(retained)
    pool = sorted(
        (
            d.candidate
            for d in decisions
            if d.eligible
            and d.candidate.stratum == selected[0].stratum
            and d.candidate.candidate_id not in selected_ids
            and evaluate_candidate(d.candidate, index).eligible
        ),
        key=_selection_key,
    )
    if len(pool) != REPLACEMENT_POOL_ROWS or pool[0].candidate_id != REPLACEMENT_ID:
        raise ValueError("successor replacement universe differs")
    selected[0] = pool[0]
    candidates = tuple(selected)
    if len({c.candidate_id for c in candidates}) != 162:
        raise ValueError("successor schedule repeats an identity")
    payload = b"".join(canonical_json_bytes(c) + b"\n" for c in candidates)
    return SuccessorSelection(candidates, pool[0], len(pool), payload)


def verify_parent_incident(repo: Path) -> None:
    repo = repo.resolve()
    authority_commit = _commit(repo, PARENT_AUTHORITY_COMMIT)
    incident_commit = _commit(repo, PARENT_INCIDENT_COMMIT)
    _ancestor(repo, authority_commit, incident_commit)
    authority = validate_canonical_bytes(
        _at_commit(repo, authority_commit, PARENT_AUTHORITY_PATH),
        Gate2ExecutionAuthority,
    )
    journal = _at_commit(repo, incident_commit, PARENT_JOURNAL_PATH)
    records = _journal_records_from_bytes(journal)
    if (
        authority.record_sha256 != PARENT_AUTHORITY_RECORD_SHA256
        or sha256_bytes(journal) != PARENT_JOURNAL_SHA256
        or len(records) != 5
        or records[-1].record_sha256 != PARENT_LAST_RECORD_SHA256
        or records[-1].event_type != "incident"
        or records[2].payload.get("request", {}).get("candidate_id") != EXPOSED_ID
        or records[3].event_type != "provider_unknown"
        or records[3].payload.get("retained_cost_usd") != "0.40000000"
        or any(r.event_type == "episode_result" for r in records)
    ):
        raise ValueError("parent incident evidence differs")


class SuccessorAuthority(AuthorityModel):
    schema_version: Literal["u8b-gate2-successor-authority/v1"] = "u8b-gate2-successor-authority/v1"
    implementation_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    implementation_paths_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_authority_commit_sha: Literal[PARENT_AUTHORITY_COMMIT] = PARENT_AUTHORITY_COMMIT
    parent_authority_record_sha256: Literal[PARENT_AUTHORITY_RECORD_SHA256] = (
        PARENT_AUTHORITY_RECORD_SHA256
    )
    parent_incident_commit_sha: Literal[PARENT_INCIDENT_COMMIT] = PARENT_INCIDENT_COMMIT
    parent_journal_sha256: Literal[PARENT_JOURNAL_SHA256] = PARENT_JOURNAL_SHA256
    exposed_candidate_id: Literal[EXPOSED_ID] = EXPOSED_ID
    replacement_algorithm: Literal[ALGORITHM] = ALGORITHM
    replacement_candidate_id: Literal[REPLACEMENT_ID] = REPLACEMENT_ID
    replacement_pool_rows: Literal[REPLACEMENT_POOL_ROWS] = REPLACEMENT_POOL_ROWS
    selected_identities_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    schedule: tuple[Gate2ScheduleItem, ...]
    schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    cumulative_hard_cap_usd: Literal["60.00000000"] = "60.00000000"
    parent_retained_liability_usd: Literal["0.40000000"] = "0.40000000"
    successor_run_hard_cap_usd: Literal["59.60000000"] = "59.60000000"
    failed_identity_permanently_retired: Literal[True] = True
    further_replacements_permitted: Literal[False] = False
    fresh_user_reauthorization_required: Literal[True] = True
    execution_authorized: Literal[False] = False
    provider_calls: Literal[0] = 0
    status: Literal["REPAIRED/PENDING_REAUTHORIZATION/NO_PROVIDER_CALLS"] = (
        "REPAIRED/PENDING_REAUTHORIZATION/NO_PROVIDER_CALLS"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self):
        if (
            len(self.schedule) != 162
            or self.schedule_sha256 != sha256_digest(self.schedule)
            or self.schedule[0].candidate_id != REPLACEMENT_ID
            or any(row.candidate_id == EXPOSED_ID for row in self.schedule)
        ):
            raise ValueError("successor schedule differs")
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("successor authority digest differs")
        return self


def _implementation_commit(repo: Path) -> str:
    commit = _commit(
        repo,
        _git(repo, "log", "-1", "--format=%H", "--", *IMPLEMENTATION_PATHS).decode().strip(),
    )
    for path in IMPLEMENTATION_PATHS:
        _at_commit(repo, commit, path)
    _ancestor(repo, PARENT_INCIDENT_COMMIT, commit)
    return commit


def build_authority(repo: Path) -> SuccessorAuthority:
    repo = repo.resolve()
    verify_parent_incident(repo)
    selection = build_successor_selection(repo)
    schedule = build_execution_schedule(selection.candidates)
    commit = _implementation_commit(repo)
    path_rows = tuple(
        {"path": path, "sha256": sha256_bytes((repo / path).read_bytes())}
        for path in IMPLEMENTATION_PATHS
    )
    values = {
        "implementation_commit_sha": commit,
        "implementation_paths_sha256": sha256_digest(path_rows),
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "selected_identities_sha256": sha256_bytes(selection.payload),
        "schedule": schedule,
        "schedule_sha256": sha256_digest(schedule),
    }
    draft = SuccessorAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return SuccessorAuthority(**payload, record_sha256=sha256_digest(payload))


def write_authority(repo: Path) -> SuccessorAuthority:
    repo = repo.resolve()
    record = build_authority(repo)
    destination = repo / AUTHORITY_PATH
    payload = canonical_json_bytes(record)
    if destination.exists() and destination.read_bytes() != payload:
        raise ValueError("refusing to replace divergent successor authority")
    atomic_write(destination, payload)
    return record


class SuccessorFreeze(AuthorityModel):
    schema_version: Literal["u8b-gate2-successor-freeze/v1"] = "u8b-gate2-successor-freeze/v1"
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_identities_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_rows: Literal[162] = 162
    provider_calls: Literal[0] = 0
    status: Literal["FROZEN/VERIFIED/PENDING_REAUTHORIZATION"] = (
        "FROZEN/VERIFIED/PENDING_REAUTHORIZATION"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self):
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("successor freeze digest differs")
        return self


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, payload in sorted(members.items()):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            z.writestr(info, payload)
    return buffer.getvalue()


def build_freeze(repo: Path) -> tuple[SuccessorFreeze, bytes]:
    repo = repo.resolve()
    authority = validate_canonical_bytes((repo / AUTHORITY_PATH).read_bytes(), SuccessorAuthority)
    if authority != build_authority(repo):
        raise ValueError("stored successor authority does not rebuild")
    authority_commit = _commit(
        repo, _git(repo, "log", "-1", "--format=%H", "--", AUTHORITY_PATH).decode().strip()
    )
    if (
        validate_canonical_bytes(
            _at_commit(repo, authority_commit, AUTHORITY_PATH), SuccessorAuthority
        )
        != authority
    ):
        raise ValueError("committed successor authority differs")
    _ancestor(repo, authority.implementation_commit_sha, authority_commit)
    selection = build_successor_selection(repo)
    manifest = canonical_json_bytes(
        {
            "schema_version": "u8b-gate2-successor-portable/v1",
            "authority_commit_sha": authority_commit,
            "authority_record_sha256": authority.record_sha256,
            "parent_journal_sha256": PARENT_JOURNAL_SHA256,
            "replacement_algorithm": ALGORITHM,
            "replacement_candidate_id": REPLACEMENT_ID,
            "replacement_pool_rows": REPLACEMENT_POOL_ROWS,
            "selected_identities_sha256": sha256_bytes(selection.payload),
        }
    )
    archive = _zip({"manifest.json": manifest, "selected_identities.jsonl": selection.payload})
    values = {
        "authority_commit_sha": authority_commit,
        "authority_record_sha256": authority.record_sha256,
        "archive_sha256": sha256_bytes(archive),
        "selected_identities_sha256": sha256_bytes(selection.payload),
    }
    draft = SuccessorFreeze.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return SuccessorFreeze(**payload, record_sha256=sha256_digest(payload)), archive


def write_freeze(repo: Path) -> SuccessorFreeze:
    repo = repo.resolve()
    freeze, archive = build_freeze(repo)
    for path, payload in (
        (ARCHIVE_PATH, archive),
        (FREEZE_PATH, canonical_json_bytes(freeze)),
    ):
        destination = repo / path
        if destination.exists() and destination.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent successor freeze: {path}")
        atomic_write(destination, payload)
    return freeze


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write-authority", action="store_true")
    group.add_argument("--write-freeze", action="store_true")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    record = write_authority(args.repo) if args.write_authority else write_freeze(args.repo)
    print(canonical_json_bytes(record).decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
