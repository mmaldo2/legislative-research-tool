"""Digest-pinned, append-only exposure lineage for heldout task families."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCHEMA_VERSION = "heldout-exposure-ledger/v1"
_EXPOSURE_BOUNDARY = "runtime_run_invoked"
_DIGEST_ENCODING = "utf8_candidate_id_newline_in_order"
_COHORT_POLICIES = {"disjoint", "exact_remaining"}
_HEAD_REGISTRY = Path("lab/eval_v2/fixtures/heldout_exposure_heads_v1.json")
_CLAIMS_ROOT = Path("lab/eval_v2/exposure_claims")
_HEAD_REGISTRY_SCHEMA = "heldout-exposure-heads/v1"
_CLAIM_SCHEMA = "heldout-exposure-claim/v1"
_CLAIM_JOURNAL_SCHEMA = "heldout-exposure-claim-journal/v1"
_PAIRWISE_CLAIM_ADAPTER = "pairwise-successor/v1"
_CASE_BRIEF_CLAIM_ADAPTER = "bill-case-brief/v1"


class _StaleHeadError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ExposureEntry:
    sequence: int
    run_id: str
    submitted_candidate_ids: tuple[str, ...]
    newly_exposed_candidate_ids: tuple[str, ...]
    previously_exposed_candidate_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ExposureLedger:
    family_id: str
    status: str
    path: Path
    sha256: str
    chain: tuple[Path, ...]
    chain_references: tuple[tuple[Path, str], ...]
    candidate_universe_ids: tuple[str, ...]
    exposed_candidate_ids: tuple[str, ...]
    remaining_candidate_ids: tuple[str, ...]
    entries: tuple[ExposureEntry, ...]


def _valid_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _ordered_ids_digest(values: Sequence[str]) -> str:
    encoded = "".join(f"{value}\n" for value in values).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _repo_path(repo_root: Path, value: object, *, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} path must be a non-empty repository-relative string")
    root = repo_root.resolve()
    relative = Path(value)
    if relative.is_absolute():
        raise ValueError(f"{label} path must be repository-relative")
    path = (root / relative).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError(f"{label} path escapes repository")
    return path


def _ledger_snapshot_path(repo_root: Path, value: object, *, label: str) -> Path:
    path = _repo_path(repo_root, value, label=label)
    unresolved = repo_root.resolve() / str(value)
    fixtures_root = _repo_path(
        repo_root,
        "lab/eval_v2/fixtures",
        label="exposure fixtures directory",
    )
    if path.parent != fixtures_root or unresolved.is_symlink():
        raise ValueError(f"{label} must be a regular top-level exposure fixture")
    return path


def _read_pinned_json(path: Path, expected_sha256: object, *, label: str) -> dict[str, Any]:
    if not _valid_sha256(expected_sha256):
        raise ValueError(f"{label} sha256 must be lowercase hexadecimal")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{label} is unavailable: {path}") from exc
    observed = hashlib.sha256(raw).hexdigest()
    if observed != expected_sha256:
        raise ValueError(
            f"{label} digest mismatch: expected {expected_sha256}, observed {observed}"
        )
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value


def validate_exposure_ledger_reference(reference: object) -> None:
    if not isinstance(reference, Mapping):
        raise ValueError("exposure_ledger must be an object")
    if not isinstance(reference.get("path"), str) or not reference["path"]:
        raise ValueError("exposure_ledger path must be a non-empty string")
    if not _valid_sha256(reference.get("sha256")):
        raise ValueError("exposure_ledger sha256 must be lowercase hexadecimal")
    if not isinstance(reference.get("family_id"), str) or not reference["family_id"]:
        raise ValueError("exposure_ledger family_id must be a non-empty string")
    if reference.get("cohort_policy") not in _COHORT_POLICIES:
        raise ValueError(
            f"exposure_ledger cohort_policy must be one of {sorted(_COHORT_POLICIES)!r}"
        )


def _artifact_reference(
    value: object,
    *,
    repo_root: Path,
    label: str,
) -> tuple[Path, str, dict[str, Any]]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} reference must be an object")
    path = _repo_path(repo_root, value.get("path"), label=label)
    digest = value.get("sha256")
    payload = _read_pinned_json(path, digest, label=label)
    assert isinstance(digest, str)
    return path, digest, payload


def _candidate_ids(value: object, *, label: str, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f"{label} must be a list of non-empty candidate IDs")
    ids = tuple(value)
    if not allow_empty and not ids:
        raise ValueError(f"{label} must not be empty")
    if len(ids) != len(set(ids)):
        raise ValueError(f"{label} must not contain duplicates")
    return ids


def _collect_ledger_chain(
    *,
    path: Path,
    expected_sha256: str,
    repo_root: Path,
    digest_label: str,
) -> list[tuple[Path, str]]:
    collected: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    current_path = path
    current_sha256 = expected_sha256
    current_label = digest_label
    while True:
        if current_path in seen:
            raise ValueError("exposure ledger predecessor cycle detected")
        seen.add(current_path)
        payload = _read_pinned_json(current_path, current_sha256, label=current_label)
        collected.append((current_path, current_sha256))
        predecessor = payload.get("predecessor")
        if predecessor is None:
            break
        if not isinstance(predecessor, Mapping):
            raise ValueError("exposure ledger predecessor must be null or an object")
        current_path = _ledger_snapshot_path(
            repo_root,
            predecessor.get("path"),
            label="predecessor ledger",
        )
        predecessor_sha = predecessor.get("sha256")
        if not _valid_sha256(predecessor_sha):
            raise ValueError("predecessor ledger sha256 must be lowercase hexadecimal")
        assert isinstance(predecessor_sha, str)
        current_sha256 = predecessor_sha
        current_label = "predecessor ledger"
    collected.reverse()
    return collected


def _load_ledger(
    *,
    path: Path,
    expected_sha256: str,
    repo_root: Path,
    digest_label: str,
) -> ExposureLedger:
    chain = _collect_ledger_chain(
        path=path,
        expected_sha256=expected_sha256,
        repo_root=repo_root,
        digest_label=digest_label,
    )
    family_id: str | None = None
    universe: tuple[str, ...] | None = None
    entries: list[ExposureEntry] = []
    exposed: list[str] = []
    run_ids: set[str] = set()
    exposed_set: set[str] = set()

    node_status = ""
    for index, (node_path, node_sha256) in enumerate(chain):
        payload = _read_pinned_json(
            node_path,
            node_sha256,
            label="exposure ledger" if index == len(chain) - 1 else "predecessor ledger",
        )
        if payload.get("schema_version") != _SCHEMA_VERSION:
            raise ValueError("unsupported exposure ledger schema_version")
        node_family_id = payload.get("family_id")
        if not isinstance(node_family_id, str) or not node_family_id:
            raise ValueError("exposure ledger family_id must be a non-empty string")
        if family_id is None:
            family_id = node_family_id
        elif node_family_id != family_id:
            raise ValueError("exposure ledger family_id differs from predecessor")
        if payload.get("exposure_boundary") != _EXPOSURE_BOUNDARY:
            raise ValueError(f"exposure ledger boundary must be {_EXPOSURE_BOUNDARY!r}")
        if payload.get("digest_encoding") != _DIGEST_ENCODING:
            raise ValueError(f"exposure ledger digest_encoding must be {_DIGEST_ENCODING!r}")
        raw_status = payload.get("status")
        if not isinstance(raw_status, str) or raw_status not in {
            "historical_import",
            "open",
            "closed",
        }:
            raise ValueError("exposure ledger status is invalid")
        if index > 0 and raw_status == "historical_import":
            raise ValueError("only the root exposure ledger may be a historical import")
        if index > 0 and node_status == "closed":
            raise ValueError("a closed exposure ledger cannot have a successor")
        node_status = raw_status

        if index == 0:
            universe = _candidate_ids(
                payload.get("candidate_universe_ids"), label="candidate_universe_ids"
            )
        elif "candidate_universe_ids" in payload:
            repeated_universe = _candidate_ids(
                payload["candidate_universe_ids"], label="candidate_universe_ids"
            )
            if repeated_universe != universe:
                raise ValueError("exposure ledger candidate universe differs from predecessor")
        assert universe is not None
        if payload.get("candidate_universe_sha256") != _ordered_ids_digest(universe):
            raise ValueError("exposure ledger candidate universe digest mismatch")

        raw_entries = payload.get("entries")
        if not isinstance(raw_entries, list):
            raise ValueError("exposure ledger entries must be a list")
        universe_set = set(universe)
        historical_import = index == 0 and payload.get("status") == "historical_import"
        for raw_entry in raw_entries:
            if not isinstance(raw_entry, Mapping):
                raise ValueError("exposure ledger entry must be an object")
            sequence = raw_entry.get("sequence")
            if sequence != len(entries) + 1:
                raise ValueError("exposure ledger entry sequence is not append-only")
            run_id = raw_entry.get("run_id")
            if not isinstance(run_id, str) or not run_id or run_id in run_ids:
                raise ValueError("exposure ledger run_id must be non-empty and unique")
            spec_path, spec_sha, spec = _artifact_reference(
                raw_entry.get("spec_snapshot"),
                repo_root=repo_root,
                label="spec snapshot artifact",
            )
            result_path, _, result = _artifact_reference(
                raw_entry.get("result"),
                repo_root=repo_root,
                label="result artifact",
            )
            result_spec_snapshot = result.get("spec_snapshot")
            if not isinstance(result_spec_snapshot, Mapping):
                raise ValueError("result artifact has no spec snapshot reference")
            if result_spec_snapshot.get("sha256") != spec_sha:
                raise ValueError("result artifact does not attest the pinned spec snapshot")
            expected_run_root = spec.get("run_root")
            if (
                not isinstance(expected_run_root, str)
                or _repo_path(
                    repo_root,
                    expected_run_root,
                    label="spec run_root",
                )
                != result_path.parent
            ):
                raise ValueError("result artifact path differs from the pinned spec run_root")
            raw_samples = spec.get("samples")
            if not isinstance(raw_samples, list) or any(
                not isinstance(sample, Mapping) for sample in raw_samples
            ):
                raise ValueError("spec samples must be a list of objects")
            spec_ids = _candidate_ids(
                [sample.get("candidate_id") for sample in raw_samples],
                label="spec candidate IDs",
            )
            result_ledger = result.get("candidate_ledger")
            if not isinstance(result_ledger, Mapping):
                raise ValueError("result artifact has no candidate exposure ledger")
            selected = _candidate_ids(result_ledger.get("selected"), label="result selected IDs")
            submitted = _candidate_ids(
                result_ledger.get("submitted"),
                label="result submitted IDs",
                allow_empty=True,
            )
            completed = _candidate_ids(
                result_ledger.get("completed"),
                label="result completed IDs",
                allow_empty=True,
            )
            scored = _candidate_ids(
                result_ledger.get("scored"),
                label="result scored IDs",
                allow_empty=True,
            )
            still_sealed = _candidate_ids(
                result_ledger.get("still_sealed"),
                label="result still-sealed IDs",
                allow_empty=True,
            )
            if selected != spec_ids or submitted != selected[: len(submitted)]:
                raise ValueError("result candidate ledger differs from its pinned spec")
            if completed != submitted[: len(completed)] or scored != completed[: len(scored)]:
                raise ValueError("result completion ledgers are not ordered submitted subsets")
            if still_sealed != selected[len(submitted) :]:
                raise ValueError("result still-sealed IDs do not match the submitted prefix")
            submitted_count = result.get("submitted_trajectory_count")
            is_v2_spec = spec.get("schema_version") == "successor-runtime-spike/v2"
            if is_v2_spec and (
                not isinstance(submitted_count, int) or isinstance(submitted_count, bool)
            ):
                raise ValueError("v2 result submitted trajectory count must be an integer")
            if submitted_count is not None and submitted_count != len(submitted):
                raise ValueError("result submitted trajectory count does not match its ledger")
            raw_cells = result.get("cells", [])
            if not isinstance(raw_cells, list):
                raise ValueError("result cells must be a list")
            observed_sample_ids: list[str] = []
            observed_completed_ids: list[str] = []
            observed_scored_ids: list[str] = []
            for cell in raw_cells:
                if not isinstance(cell, Mapping):
                    raise ValueError("result cell must be an object")
                raw_cell_samples = cell.get("samples", [])
                if not isinstance(raw_cell_samples, list):
                    raise ValueError("result cell samples must be a list")
                for sample in raw_cell_samples:
                    if not isinstance(sample, Mapping):
                        raise ValueError("result sample must be an object")
                    sample_id = sample.get("candidate_id")
                    if not isinstance(sample_id, str) or not sample_id:
                        raise ValueError("result sample candidate_id must be non-empty")
                    observed_sample_ids.append(sample_id)
                    if sample.get("operational_status") == "MODEL_OUTCOME":
                        observed_completed_ids.append(sample_id)
                        if isinstance(sample.get("scores"), Mapping):
                            observed_scored_ids.append(sample_id)
            if tuple(observed_sample_ids) != submitted:
                raise ValueError("result samples do not exactly match submitted candidates")
            if tuple(observed_completed_ids) != completed or tuple(observed_scored_ids) != scored:
                raise ValueError("result samples contradict completion or scoring ledgers")
            captured_count = result.get("captured_trajectory_count")
            trajectory_count = result.get("trajectory_count")
            if is_v2_spec and (
                not isinstance(captured_count, int)
                or isinstance(captured_count, bool)
                or not isinstance(trajectory_count, int)
                or isinstance(trajectory_count, bool)
            ):
                raise ValueError("v2 result captured trajectory counts must be integers")
            if captured_count is not None and captured_count != len(observed_sample_ids):
                raise ValueError("result captured trajectory count does not match its samples")
            if is_v2_spec and trajectory_count != len(observed_sample_ids):
                raise ValueError("result trajectory count does not match its samples")
            outside = tuple(
                candidate_id for candidate_id in submitted if candidate_id not in universe_set
            )
            if outside:
                raise ValueError(
                    f"result submitted IDs fall outside the exposure family: {outside!r}"
                )
            previous = tuple(
                candidate_id for candidate_id in submitted if candidate_id in exposed_set
            )
            if previous and not (
                historical_import
                and isinstance(raw_entry.get("historical_overlap_reason"), str)
                and raw_entry["historical_overlap_reason"]
            ):
                raise ValueError("append-only exposure entry resubmits an exposed candidate")
            newly_exposed = tuple(
                candidate_id for candidate_id in submitted if candidate_id not in exposed_set
            )
            exposed.extend(newly_exposed)
            exposed_set.update(newly_exposed)
            entries.append(
                ExposureEntry(
                    sequence=sequence,
                    run_id=run_id,
                    submitted_candidate_ids=submitted,
                    newly_exposed_candidate_ids=newly_exposed,
                    previously_exposed_candidate_ids=previous,
                )
            )
            run_ids.add(run_id)
            if spec_path == result_path:
                raise ValueError("spec snapshot and result artifact paths must differ")

        expected_remaining = tuple(
            candidate_id for candidate_id in universe if candidate_id not in exposed_set
        )
        recorded_exposed = _candidate_ids(
            payload.get("cumulative_exposed_candidate_ids"),
            label="cumulative_exposed_candidate_ids",
            allow_empty=True,
        )
        recorded_remaining = _candidate_ids(
            payload.get("remaining_candidate_ids"),
            label="remaining_candidate_ids",
            allow_empty=True,
        )
        if recorded_exposed != tuple(exposed):
            raise ValueError("exposure ledger cumulative exposed IDs do not match pinned results")
        if recorded_remaining != expected_remaining:
            raise ValueError("exposure ledger remaining IDs do not match pinned results")
        if payload.get("cumulative_exposed_candidate_ids_sha256") != _ordered_ids_digest(exposed):
            raise ValueError("exposure ledger cumulative exposed digest mismatch")
        if payload.get("remaining_candidate_ids_sha256") != _ordered_ids_digest(expected_remaining):
            raise ValueError("exposure ledger remaining digest mismatch")

    assert family_id is not None and universe is not None
    if node_status == "closed" and expected_remaining:
        raise ValueError("closed exposure ledger must not retain candidates")
    return ExposureLedger(
        family_id=family_id,
        status=node_status,
        path=path,
        sha256=expected_sha256,
        chain=tuple(node_path for node_path, _ in chain),
        chain_references=tuple(chain),
        candidate_universe_ids=universe,
        exposed_candidate_ids=tuple(exposed),
        remaining_candidate_ids=expected_remaining,
        entries=tuple(entries),
    )


def _current_head_reference(repo_root: Path, family_id: str) -> tuple[dict[str, Any], str]:
    registry_path = _repo_path(
        repo_root,
        _HEAD_REGISTRY.as_posix(),
        label="exposure head registry",
    )
    try:
        raw = registry_path.read_bytes()
        registry = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("exposure head registry is unavailable or malformed") from exc
    if not isinstance(registry, Mapping) or registry.get("schema_version") != _HEAD_REGISTRY_SCHEMA:
        raise ValueError("unsupported exposure head registry schema_version")
    families = registry.get("families")
    if not isinstance(families, Mapping):
        raise ValueError("exposure head registry families must be an object")
    reference = families.get(family_id)
    if not isinstance(reference, Mapping):
        raise ValueError(f"exposure family has no canonical head: {family_id!r}")
    path = reference.get("path")
    sha256 = reference.get("sha256")
    if not isinstance(path, str) or not path or not _valid_sha256(sha256):
        raise ValueError("canonical exposure head reference is malformed")
    claim_head = reference.get("claim_head")
    if claim_head is not None and (
        not isinstance(claim_head, Mapping)
        or not isinstance(claim_head.get("path"), str)
        or not claim_head["path"]
        or not _valid_sha256(claim_head.get("sha256"))
    ):
        raise ValueError("canonical exposure claim head is malformed")
    assert isinstance(sha256, str)
    _require_maximal_snapshot_head(
        repo_root,
        family_id=family_id,
        current_path=path,
        current_sha256=sha256,
    )
    return {
        "path": path,
        "sha256": sha256,
        "claim_head": dict(claim_head) if isinstance(claim_head, Mapping) else None,
    }, hashlib.sha256(raw).hexdigest()


def _require_maximal_snapshot_head(
    repo_root: Path,
    *,
    family_id: str,
    current_path: str,
    current_sha256: str,
) -> None:
    discovered = _discover_exposure_snapshots(repo_root)
    nodes = {
        path: (digest, payload)
        for path, (digest, payload) in discovered.items()
        if payload.get("family_id") == family_id
    }
    if not nodes:
        raise ValueError(f"exposure family has no discoverable snapshot: {family_id!r}")
    predecessor_paths: set[Path] = set()
    for _, payload in nodes.values():
        predecessor = payload.get("predecessor")
        if predecessor is None:
            continue
        if not isinstance(predecessor, Mapping):
            raise ValueError("exposure ledger predecessor must be null or an object")
        predecessor_path = _ledger_snapshot_path(
            repo_root,
            predecessor.get("path"),
            label="predecessor ledger",
        )
        predecessor_sha256 = predecessor.get("sha256")
        known_predecessor = nodes.get(predecessor_path)
        if known_predecessor is not None and known_predecessor[0] != predecessor_sha256:
            raise ValueError("discovered exposure ledger predecessor digest mismatch")
        predecessor_paths.add(predecessor_path)
    tips = set(nodes).difference(predecessor_paths)
    expected_path = _ledger_snapshot_path(
        repo_root,
        current_path,
        label="canonical exposure head",
    )
    if tips != {expected_path} or nodes.get(expected_path, (None,))[0] != current_sha256:
        raise ValueError("canonical exposure head is not the unique maximal family snapshot")


def _discover_exposure_snapshots(
    repo_root: Path,
) -> dict[Path, tuple[str, Mapping[str, Any]]]:
    fixtures_root = _repo_path(
        repo_root,
        "lab/eval_v2/fixtures",
        label="exposure fixtures directory",
    )
    nodes: dict[Path, tuple[str, Mapping[str, Any]]] = {}
    for path in sorted(fixtures_root.glob("*.json")):
        if path.is_symlink():
            continue
        try:
            raw = path.read_bytes()
            payload = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if (
            isinstance(payload, Mapping)
            and payload.get("schema_version") == _SCHEMA_VERSION
            and isinstance(payload.get("family_id"), str)
            and payload["family_id"]
        ):
            nodes[path.resolve()] = (hashlib.sha256(raw).hexdigest(), payload)
    return nodes


def _require_current_head(
    reference: Mapping[str, Any],
    *,
    repo_root: Path,
) -> tuple[str, dict[str, Any], str]:
    family_id = reference.get("family_id")
    if not isinstance(family_id, str) or not family_id:
        raise ValueError("exposure_ledger family_id must be a non-empty string")
    current, registry_sha256 = _current_head_reference(repo_root, family_id)
    if reference.get("path") != current["path"] or reference.get("sha256") != current["sha256"]:
        raise _StaleHeadError("exposure ledger reference is not the canonical current family head")
    return family_id, current, registry_sha256


def _claim_filename(candidate_id: str) -> str:
    return f"{hashlib.sha256(candidate_id.encode('utf-8')).hexdigest()}.json"


def _claims_directory(repo_root: Path, family_id: str) -> Path:
    family_directory = hashlib.sha256(family_id.encode("utf-8")).hexdigest()
    return _repo_path(
        repo_root,
        (_CLAIMS_ROOT / family_directory).as_posix(),
        label="exposure claims directory",
    )


def _load_claims(
    ledger: ExposureLedger,
    *,
    repo_root: Path,
    claim_head: object,
    allow_orphans: bool = False,
) -> tuple[dict[str, dict[str, Any]], tuple[dict[str, str], ...]]:
    claims_dir = _claims_directory(repo_root, ledger.family_id)
    if claims_dir.exists() and not claims_dir.is_dir():
        raise ValueError("exposure claims path is not a directory")
    valid_heads = {
        (node_path.resolve(), node_sha256) for node_path, node_sha256 in ledger.chain_references
    }
    journal: list[tuple[Path, str, dict[str, Any]]] = []
    seen: set[Path] = set()
    current = claim_head
    while current is not None:
        if not isinstance(current, Mapping):
            raise ValueError("exposure claim journal head must be null or an object")
        path = _repo_path(
            repo_root,
            current.get("path"),
            label="exposure claim journal",
        )
        if path.parent != claims_dir / "journal":
            raise ValueError("exposure claim journal is outside its family directory")
        sha256 = current.get("sha256")
        if not _valid_sha256(sha256):
            raise ValueError("exposure claim journal sha256 must be lowercase hexadecimal")
        if path in seen:
            raise ValueError("exposure claim journal cycle detected")
        seen.add(path)
        assert isinstance(sha256, str)
        payload = _read_pinned_json(path, sha256, label="exposure claim journal")
        journal.append((path, sha256, payload))
        current = payload.get("predecessor")
    journal.reverse()

    claims: dict[str, dict[str, Any]] = {}
    artifacts: list[dict[str, str]] = []
    expected_paths: set[Path] = set()
    for index, (_, _, journal_entry) in enumerate(journal, start=1):
        if journal_entry.get("schema_version") != _CLAIM_JOURNAL_SCHEMA:
            raise ValueError("unsupported exposure claim journal schema_version")
        if journal_entry.get("family_id") != ledger.family_id:
            raise ValueError("exposure claim journal family differs from the ledger")
        if journal_entry.get("sequence") != index:
            raise ValueError("exposure claim journal sequence is not append-only")
        path, digest, claim = _artifact_reference(
            journal_entry.get("claim"),
            repo_root=repo_root,
            label="exposure claim artifact",
        )
        expected_paths.add(path)
        if not path.resolve().is_relative_to(repo_root.resolve()):
            raise ValueError("exposure claim path escapes repository")
        if path.parent != claims_dir:
            raise ValueError("exposure claim artifact is outside its family directory")
        if not isinstance(claim, Mapping) or claim.get("schema_version") != _CLAIM_SCHEMA:
            raise ValueError("unsupported exposure claim schema_version")
        if claim.get("family_id") != ledger.family_id:
            raise ValueError("exposure claim family differs from its claims directory")
        if claim.get("exposure_boundary") != _EXPOSURE_BOUNDARY:
            raise ValueError("exposure claim boundary is invalid")
        candidate_id = claim.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id:
            raise ValueError("exposure claim candidate_id must be non-empty")
        if path.name != _claim_filename(candidate_id):
            raise ValueError("exposure claim filename does not match its candidate_id")
        if candidate_id in claims:
            raise ValueError("duplicate exposure claim candidate_id")
        raw_head = claim.get("ledger_head")
        if not isinstance(raw_head, Mapping):
            raise ValueError("exposure claim ledger_head must be an object")
        head_path = _ledger_snapshot_path(
            repo_root,
            raw_head.get("path"),
            label="exposure claim ledger head",
        )
        head_sha256 = raw_head.get("sha256")
        if not _valid_sha256(head_sha256) or (head_path, head_sha256) not in valid_heads:
            raise ValueError("exposure claim ledger head is not in the canonical chain")
        _, _, spec = _artifact_reference(
            claim.get("spec_snapshot"),
            repo_root=repo_root,
            label="exposure claim spec snapshot",
        )
        run_id = claim.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("exposure claim run_id must be non-empty")
        _validate_claim_spec(
            spec,
            candidate_id=candidate_id,
            family_id=ledger.family_id,
            ledger_head=raw_head,
            run_id=run_id,
        )
        claims[candidate_id] = dict(claim)
        artifacts.append(
            {
                "path": path.relative_to(repo_root.resolve()).as_posix(),
                "sha256": digest,
            }
        )
    actual_paths = (
        {path.resolve() for path in claims_dir.glob("*.json")} if claims_dir.exists() else set()
    )
    if not allow_orphans and actual_paths != expected_paths:
        raise ValueError("exposure claim directory differs from the pinned journal")
    journal_dir = claims_dir / "journal"
    expected_journal_paths = {path.resolve() for path, _, _ in journal}
    actual_journal_paths = (
        {path.resolve() for path in journal_dir.glob("*.json")} if journal_dir.exists() else set()
    )
    if not allow_orphans and actual_journal_paths != expected_journal_paths:
        raise ValueError("exposure claim journal differs from its canonical head")
    return claims, tuple(artifacts)


def _validate_claim_spec(
    spec: Mapping[str, Any],
    *,
    candidate_id: str,
    family_id: str,
    ledger_head: Mapping[str, Any],
    run_id: str,
) -> None:
    adapter = spec.get("claim_adapter", _PAIRWISE_CLAIM_ADAPTER)
    if adapter == _CASE_BRIEF_CLAIM_ADAPTER:
        _validate_case_brief_claim_spec(
            spec,
            candidate_id=candidate_id,
            family_id=family_id,
            ledger_head=ledger_head,
            run_id=run_id,
        )
        return
    if adapter != _PAIRWISE_CLAIM_ADAPTER:
        raise ValueError("exposure claim spec uses an unknown closed adapter")
    if spec.get("schema_version") != "successor-runtime-spike/v2":
        raise ValueError("exposure claim spec must use successor-runtime-spike/v2")
    decision_rule = spec.get("decision_rule")
    if not isinstance(decision_rule, Mapping) or decision_rule.get("mode") != (
        "heldout_plumbing_contract_v1"
    ):
        raise ValueError("exposure claim spec must use the heldout plumbing contract")
    spec_reference = spec.get("exposure_ledger")
    if not isinstance(spec_reference, Mapping) or any(
        spec_reference.get(field) != expected
        for field, expected in {
            "family_id": family_id,
            "path": ledger_head.get("path"),
            "sha256": ledger_head.get("sha256"),
        }.items()
    ):
        raise ValueError("exposure claim spec is not bound to its ledger head")
    if spec.get("run_root") != run_id:
        raise ValueError("exposure claim run_id differs from its pinned spec")
    raw_samples = spec.get("samples")
    if not isinstance(raw_samples, list) or not any(
        isinstance(sample, Mapping) and sample.get("candidate_id") == candidate_id
        for sample in raw_samples
    ):
        raise ValueError("exposure claim candidate is absent from its pinned spec")


def _validate_case_brief_claim_spec(
    spec: Mapping[str, Any],
    *,
    candidate_id: str,
    family_id: str,
    ledger_head: Mapping[str, Any],
    run_id: str,
) -> None:
    if spec.get("schema_version") != "bill-case-brief-run-spec/v1":
        raise ValueError("case-brief exposure claim spec has an unsupported schema")
    if not _valid_sha256(spec.get("scientific_manifest_sha256")):
        raise ValueError("case-brief claim spec lacks a scientific manifest digest")
    spec_reference = spec.get("exposure_ledger")
    if not isinstance(spec_reference, Mapping) or any(
        spec_reference.get(field) != expected
        for field, expected in {
            "family_id": family_id,
            "path": ledger_head.get("path"),
            "sha256": ledger_head.get("sha256"),
        }.items()
    ):
        raise ValueError("case-brief claim spec is not bound to its ledger head")
    if spec.get("run_id") != run_id:
        raise ValueError("case-brief exposure claim run_id differs from its pinned spec")
    raw_cases = spec.get("cases")
    if not isinstance(raw_cases, list) or not any(
        isinstance(case, Mapping) and case.get("case_id") == candidate_id for case in raw_cases
    ):
        raise ValueError("case-brief claim candidate is absent from its pinned spec")


def _write_exclusive(path: Path, raw: bytes, *, label: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        raise ValueError(f"{label} already exists") from exc
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


@contextmanager
def _exclusive_registry_lock(path: Path) -> Iterator[None]:
    """Serialize registry transactions with a lock released on process exit."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
            os.fsync(stream.fileno())
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            except OSError as exc:
                raise ValueError("exposure claim registry is already locked") from exc
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            return

        import fcntl

        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            raise ValueError("exposure claim registry is already locked") from exc
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _update_claim_head(
    *,
    repo_root: Path,
    family_id: str,
    expected_registry_sha256: str,
    claim_head: Mapping[str, str],
) -> str:
    registry_path = _repo_path(
        repo_root,
        _HEAD_REGISTRY.as_posix(),
        label="exposure head registry",
    )
    raw = registry_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_registry_sha256:
        raise ValueError("exposure head registry changed during claim creation")
    registry = json.loads(raw)
    if not isinstance(registry, dict) or not isinstance(registry.get("families"), dict):
        raise ValueError("exposure head registry is malformed")
    family = registry["families"].get(family_id)
    if not isinstance(family, dict):
        raise ValueError("exposure family disappeared during claim creation")
    family["claim_head"] = dict(claim_head)
    updated = (json.dumps(registry, indent=2, sort_keys=True) + "\n").encode("utf-8")
    temporary = registry_path.with_name(
        f".{registry_path.name}.{os.getpid()}.{hashlib.sha256(updated).hexdigest()[:12]}.tmp"
    )
    _write_exclusive(temporary, updated, label="temporary exposure head registry")
    os.replace(temporary, registry_path)
    return hashlib.sha256(updated).hexdigest()


def create_exposure_genesis(
    *,
    family_id: str,
    candidate_ids: Sequence[str],
    scientific_manifest_sha256: str,
    output_path: Path,
    repo_root: Path,
    claim_adapter: str = _CASE_BRIEF_CLAIM_ADAPTER,
) -> dict[str, str]:
    """Publish an immutable open-family root; registration is a separate CAS step."""

    if not family_id or not _valid_sha256(scientific_manifest_sha256):
        raise ValueError("exposure genesis requires family and scientific identities")
    if claim_adapter not in {_PAIRWISE_CLAIM_ADAPTER, _CASE_BRIEF_CLAIM_ADAPTER}:
        raise ValueError("exposure genesis uses an unknown claim adapter")
    universe = _candidate_ids(list(candidate_ids), label="candidate_universe_ids")
    fixtures_root = _repo_path(repo_root, "lab/eval_v2/fixtures", label="fixtures")
    path = output_path.resolve()
    if path.parent != fixtures_root or path.suffix != ".json":
        raise ValueError("exposure genesis must be a top-level JSON fixture")
    payload = {
        "schema_version": _SCHEMA_VERSION,
        "family_id": family_id,
        "status": "open",
        "exposure_boundary": _EXPOSURE_BOUNDARY,
        "digest_encoding": _DIGEST_ENCODING,
        "claim_adapter": claim_adapter,
        "scientific_manifest_sha256": scientific_manifest_sha256,
        "predecessor": None,
        "candidate_universe_ids": list(universe),
        "candidate_universe_sha256": _ordered_ids_digest(universe),
        "entries": [],
        "cumulative_exposed_candidate_ids": [],
        "cumulative_exposed_candidate_ids_sha256": _ordered_ids_digest(()),
        "remaining_candidate_ids": list(universe),
        "remaining_candidate_ids_sha256": _ordered_ids_digest(universe),
    }
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("existing exposure genesis differs")
    else:
        _write_exclusive(path, raw, label="exposure genesis")
    return {
        "path": path.relative_to(repo_root.resolve()).as_posix(),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "family_id": family_id,
        "cohort_policy": "exact_remaining",
    }


def register_exposure_genesis(
    reference: Mapping[str, Any],
    *,
    repo_root: Path,
) -> str:
    """Register one already-durable genesis idempotently under the shared lock."""

    ledger = load_exposure_ledger(reference, repo_root=repo_root)
    if len(ledger.chain) != 1 or ledger.entries:
        raise ValueError("only an entry-free root may be registered as exposure genesis")
    registry_path = _repo_path(
        repo_root,
        _HEAD_REGISTRY.as_posix(),
        label="exposure head registry",
    )
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = registry_path.with_name(".heldout-exposure-heads.lock")
    with _exclusive_registry_lock(lock_path):
        if registry_path.exists():
            registry = json.loads(registry_path.read_bytes())
        else:
            registry = {"schema_version": _HEAD_REGISTRY_SCHEMA, "families": {}}
        if (
            not isinstance(registry, dict)
            or registry.get("schema_version") != _HEAD_REGISTRY_SCHEMA
            or not isinstance(registry.get("families"), dict)
        ):
            raise ValueError("exposure head registry is malformed")
        expected = {
            "path": str(reference["path"]),
            "sha256": str(reference["sha256"]),
            "claim_head": None,
        }
        existing = registry["families"].get(ledger.family_id)
        if existing is not None and existing != expected:
            raise ValueError("exposure family is already registered with another genesis")
        registry["families"][ledger.family_id] = expected
        updated = (json.dumps(registry, indent=2, sort_keys=True) + "\n").encode("utf-8")
        if registry_path.exists() and registry_path.read_bytes() == updated:
            return hashlib.sha256(updated).hexdigest()
        temporary = registry_path.with_name(
            f".{registry_path.name}.{os.getpid()}.{hashlib.sha256(updated).hexdigest()[:12]}.tmp"
        )
        _write_exclusive(temporary, updated, label="temporary exposure head registry")
        os.replace(temporary, registry_path)
        return hashlib.sha256(updated).hexdigest()


def reconcile_exposure_claims(
    reference: Mapping[str, Any],
    *,
    repo_root: Path,
) -> dict[str, Any]:
    """Adopt one valid crash-orphan claim/journal without ever resealing it."""

    validate_exposure_ledger_reference(reference)
    family_id = str(reference["family_id"])
    registry_path = _repo_path(
        repo_root,
        _HEAD_REGISTRY.as_posix(),
        label="exposure head registry",
    )
    lock_path = registry_path.with_name(".heldout-exposure-heads.lock")
    with _exclusive_registry_lock(lock_path):
        _, current, registry_sha256 = _require_current_head(reference, repo_root=repo_root)
        ledger = load_exposure_ledger(reference, repo_root=repo_root)
        committed, _ = _load_claims(
            ledger,
            repo_root=repo_root,
            claim_head=current.get("claim_head"),
            allow_orphans=True,
        )
        claims_dir = _claims_directory(repo_root, family_id)
        committed_paths = {_claim_filename(candidate_id) for candidate_id in committed}
        orphan_claims = sorted(
            path for path in claims_dir.glob("*.json") if path.name not in committed_paths
        )
        journal_dir = claims_dir / "journal"
        committed_journals: set[Path] = set()
        cursor = current.get("claim_head")
        while isinstance(cursor, Mapping):
            journal_path, _, payload = _artifact_reference(
                cursor,
                repo_root=repo_root,
                label="exposure claim journal",
            )
            committed_journals.add(journal_path.resolve())
            cursor = payload.get("predecessor")
        orphan_journals = sorted(
            path for path in journal_dir.glob("*.json") if path.resolve() not in committed_journals
        )
        if not orphan_claims and not orphan_journals:
            return {"adopted": False, "claim_count": len(committed)}
        if len(orphan_claims) != 1 or len(orphan_journals) > 1:
            raise ValueError("conflicting exposure claim orphans require operator intervention")

        claim_path = orphan_claims[0]
        claim_raw = claim_path.read_bytes()
        claim_reference = {
            "path": claim_path.relative_to(repo_root.resolve()).as_posix(),
            "sha256": hashlib.sha256(claim_raw).hexdigest(),
        }
        if orphan_journals:
            journal_path = orphan_journals[0]
            journal_raw = journal_path.read_bytes()
            journal_payload = json.loads(journal_raw)
            if journal_payload.get("predecessor") != current.get("claim_head") or (
                journal_payload.get("claim") != claim_reference
            ):
                raise ValueError("orphan exposure journal does not extend the canonical head")
        else:
            journal_payload = {
                "schema_version": _CLAIM_JOURNAL_SCHEMA,
                "family_id": family_id,
                "sequence": len(committed) + 1,
                "predecessor": current.get("claim_head"),
                "claim": claim_reference,
            }
            journal_raw = (json.dumps(journal_payload, indent=2, sort_keys=True) + "\n").encode(
                "utf-8"
            )
            journal_dir.mkdir(parents=True, exist_ok=True)
            journal_path = journal_dir / (
                f"{len(committed) + 1:08d}_{claim_reference['sha256'][:12]}.json"
            )
            _write_exclusive(journal_path, journal_raw, label="recovered claim journal")
        journal_reference = {
            "path": journal_path.relative_to(repo_root.resolve()).as_posix(),
            "sha256": hashlib.sha256(journal_raw).hexdigest(),
        }
        _load_claims(
            ledger,
            repo_root=repo_root,
            claim_head=journal_reference,
        )
        updated_registry_sha256 = _update_claim_head(
            repo_root=repo_root,
            family_id=family_id,
            expected_registry_sha256=registry_sha256,
            claim_head=journal_reference,
        )
        return {
            "adopted": True,
            "claim": claim_reference,
            "journal": journal_reference,
            "head_registry_sha256": updated_registry_sha256,
        }


def claim_exposure_candidate(
    reference: Mapping[str, Any],
    candidate_id: str,
    *,
    spec_snapshot: Mapping[str, str],
    run_id: str,
    repo_root: Path,
) -> dict[str, str]:
    """Durably claim one candidate immediately before invoking the research runtime."""

    validate_exposure_ledger_reference(reference)
    family_id = str(reference["family_id"])
    claims_dir = _claims_directory(repo_root, family_id)
    claims_dir.mkdir(parents=True, exist_ok=True)
    registry_path = _repo_path(
        repo_root,
        _HEAD_REGISTRY.as_posix(),
        label="exposure head registry",
    )
    lock_path = registry_path.with_name(".heldout-exposure-heads.lock")
    with _exclusive_registry_lock(lock_path):
        family_id, current, registry_sha256 = _require_current_head(
            reference,
            repo_root=repo_root,
        )
        ledger = load_exposure_ledger(reference, repo_root=repo_root)
        claims, _ = _load_claims(
            ledger,
            repo_root=repo_root,
            claim_head=current.get("claim_head"),
        )
        if candidate_id not in ledger.candidate_universe_ids:
            raise ValueError("exposure claim candidate is outside the family universe")
        if candidate_id in ledger.exposed_candidate_ids or candidate_id in claims:
            raise ValueError("exposure claim candidate is already exposed")
        _, spec_sha256, spec = _artifact_reference(
            spec_snapshot,
            repo_root=repo_root,
            label="exposure claim spec snapshot",
        )
        ledger_head = {
            "path": str(reference["path"]),
            "sha256": str(reference["sha256"]),
        }
        _validate_claim_spec(
            spec,
            candidate_id=candidate_id,
            family_id=family_id,
            ledger_head=ledger_head,
            run_id=run_id,
        )
        claim_path = claims_dir / _claim_filename(candidate_id)
        claim = {
            "schema_version": _CLAIM_SCHEMA,
            "family_id": family_id,
            "candidate_id": candidate_id,
            "exposure_boundary": _EXPOSURE_BOUNDARY,
            "ledger_head": ledger_head,
            "spec_snapshot": {
                "path": str(spec_snapshot["path"]),
                "sha256": spec_sha256,
            },
            "run_id": run_id,
        }
        claim_raw = (json.dumps(claim, indent=2, sort_keys=True) + "\n").encode("utf-8")
        _write_exclusive(claim_path, claim_raw, label="exposure claim candidate")
        claim_reference = {
            "path": claim_path.relative_to(repo_root.resolve()).as_posix(),
            "sha256": hashlib.sha256(claim_raw).hexdigest(),
        }
        sequence = len(claims) + 1
        journal_entry = {
            "schema_version": _CLAIM_JOURNAL_SCHEMA,
            "family_id": family_id,
            "sequence": sequence,
            "predecessor": current.get("claim_head"),
            "claim": claim_reference,
        }
        journal_raw = (json.dumps(journal_entry, indent=2, sort_keys=True) + "\n").encode("utf-8")
        journal_dir = claims_dir / "journal"
        journal_dir.mkdir(parents=True, exist_ok=True)
        journal_path = journal_dir / (f"{sequence:08d}_{claim_reference['sha256'][:12]}.json")
        _write_exclusive(journal_path, journal_raw, label="exposure claim journal entry")
        journal_reference = {
            "path": journal_path.relative_to(repo_root.resolve()).as_posix(),
            "sha256": hashlib.sha256(journal_raw).hexdigest(),
        }
        updated_registry_sha256 = _update_claim_head(
            repo_root=repo_root,
            family_id=family_id,
            expected_registry_sha256=registry_sha256,
            claim_head=journal_reference,
        )
        return {
            **claim_reference,
            "journal_path": journal_reference["path"],
            "journal_sha256": journal_reference["sha256"],
            "head_registry_sha256": updated_registry_sha256,
        }


def load_exposure_ledger(
    reference: Mapping[str, Any],
    *,
    repo_root: Path,
) -> ExposureLedger:
    """Load the complete immutable ledger chain and verify every pinned artifact."""

    validate_exposure_ledger_reference(reference)
    path = _ledger_snapshot_path(repo_root, reference["path"], label="exposure ledger")
    ledger = _load_ledger(
        path=path,
        expected_sha256=str(reference["sha256"]),
        repo_root=repo_root.resolve(),
        digest_label="exposure ledger",
    )
    if ledger.family_id != reference["family_id"]:
        raise ValueError("exposure ledger family_id differs from the pinned reference")
    return ledger


def registered_exposure_families(
    candidate_ids: Sequence[str],
    *,
    repo_root: Path,
) -> tuple[str, ...]:
    """Return registered families containing any proposed candidate ID."""

    registry_path = (repo_root.resolve() / _HEAD_REGISTRY).resolve()
    if not registry_path.exists():
        if _discover_exposure_snapshots(repo_root):
            raise ValueError("exposure head registry is unavailable")
        return ()
    if not registry_path.is_relative_to(repo_root.resolve()):
        raise ValueError("exposure head registry path escapes repository")
    try:
        registry = json.loads(registry_path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("exposure head registry is unavailable or malformed") from exc
    if not isinstance(registry, Mapping) or registry.get("schema_version") != (
        _HEAD_REGISTRY_SCHEMA
    ):
        raise ValueError("unsupported exposure head registry schema_version")
    families = registry.get("families")
    if not isinstance(families, Mapping):
        raise ValueError("exposure head registry families must be an object")
    discovered_families = {
        str(payload["family_id"]) for _, payload in _discover_exposure_snapshots(repo_root).values()
    }
    if set(families) != discovered_families:
        raise ValueError("exposure head registry is not a complete family catalog")
    proposed = set(candidate_ids)
    matches: list[str] = []
    for family_id, raw_reference in families.items():
        if not isinstance(family_id, str) or not isinstance(raw_reference, Mapping):
            raise ValueError("exposure head registry family entry is malformed")
        current, _ = _current_head_reference(repo_root, family_id)
        reference = {
            "path": current["path"],
            "sha256": current["sha256"],
            "family_id": family_id,
            "cohort_policy": "disjoint",
        }
        ledger = load_exposure_ledger(reference, repo_root=repo_root)
        if proposed.intersection(ledger.candidate_universe_ids):
            matches.append(family_id)
    return tuple(matches)


def audit_exposure_cohort(
    reference: Mapping[str, Any],
    candidate_ids: Sequence[str],
    *,
    repo_root: Path,
    require_current_head: bool = False,
) -> dict[str, Any]:
    """Fail closed when a proposed heldout cohort is reused, foreign, or not the remainder."""

    proposed = tuple(str(candidate_id) for candidate_id in candidate_ids)
    raw_reference: Mapping[str, Any] = reference if isinstance(reference, Mapping) else {}
    try:
        family_id = raw_reference.get("family_id")
        if not isinstance(family_id, str) or not family_id:
            raise ValueError("exposure_ledger family_id must be a non-empty string")
        if require_current_head:
            _, current, registry_sha256 = _require_current_head(
                raw_reference,
                repo_root=repo_root,
            )
        else:
            current, registry_sha256 = _current_head_reference(repo_root, family_id)
        ledger = load_exposure_ledger(raw_reference, repo_root=repo_root)
        claims, claim_artifacts = _load_claims(
            ledger,
            repo_root=repo_root,
            claim_head=current.get("claim_head"),
        )
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        error_reason = (
            "ledger_not_current_head" if isinstance(exc, _StaleHeadError) else "ledger_invalid"
        )
        return {
            "schema_version": "heldout-exposure-audit/v1",
            "valid": False,
            "ledger_path": str(raw_reference.get("path", "")),
            "ledger_sha256": str(raw_reference.get("sha256", "")),
            "family_id": str(raw_reference.get("family_id", "")),
            "cohort_policy": str(raw_reference.get("cohort_policy", "")),
            "candidate_ids": list(proposed),
            "overlapping_candidate_ids": [],
            "outside_candidate_ids": [],
            "reasons": [error_reason],
            "error": f"{type(exc).__name__}: {exc}",
        }

    universe = set(ledger.candidate_universe_ids)
    exposed = {*ledger.exposed_candidate_ids, *claims}
    overlap = [candidate_id for candidate_id in proposed if candidate_id in exposed]
    outside = [candidate_id for candidate_id in proposed if candidate_id not in universe]
    reasons: list[str] = []
    if len(proposed) != len(set(proposed)):
        reasons.append("duplicate_candidate_id")
    if overlap:
        reasons.append("candidate_already_exposed")
    if outside:
        reasons.append("candidate_outside_ledger_universe")
    effective_remaining = tuple(
        candidate_id
        for candidate_id in ledger.candidate_universe_ids
        if candidate_id not in exposed
    )
    if reference["cohort_policy"] == "exact_remaining" and proposed != effective_remaining:
        reasons.append("cohort_differs_from_exact_remaining_set")
    return {
        "schema_version": "heldout-exposure-audit/v1",
        "valid": not reasons,
        "ledger_path": str(reference["path"]),
        "ledger_sha256": ledger.sha256,
        "ledger_chain": [str(path) for path in ledger.chain],
        "head_registry_sha256": registry_sha256,
        "claim_journal_head": current.get("claim_head"),
        "family_id": ledger.family_id,
        "cohort_policy": str(reference["cohort_policy"]),
        "candidate_ids": list(proposed),
        "universe_count": len(ledger.candidate_universe_ids),
        "prior_exposed_count": len(exposed),
        "snapshot_exposed_count": len(ledger.exposed_candidate_ids),
        "write_ahead_claim_count": len(claims),
        "write_ahead_claims": list(claim_artifacts),
        "remaining_count": len(effective_remaining),
        "overlapping_candidate_ids": overlap,
        "outside_candidate_ids": outside,
        "reasons": reasons,
    }


__all__ = [
    "ExposureEntry",
    "ExposureLedger",
    "audit_exposure_cohort",
    "claim_exposure_candidate",
    "create_exposure_genesis",
    "load_exposure_ledger",
    "reconcile_exposure_claims",
    "register_exposure_genesis",
    "registered_exposure_families",
    "validate_exposure_ledger_reference",
]
