"""Fail-closed resume checks shared by paid corpus-generation runners."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from lab.trace import TraceRecord, message_stream_sha256, normalized_file_bytes

from .models import ExecutionMode


def _canonical(value):
    return json.loads(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str))


def assert_production_resume(
    manifest, *, run_id: str, rollout_seed: int, frozen_params: dict
) -> None:
    if (
        manifest.execution_mode != ExecutionMode.PRODUCTION
        or manifest.qualification_authority_binding_hash is None
    ):
        raise RuntimeError("resume requires a manifest with production authority")
    if manifest.run_id != run_id:
        raise RuntimeError(f"resume run_id moved: {manifest.run_id!r} != {run_id!r}")
    if manifest.rollout_seed != rollout_seed:
        raise RuntimeError(
            f"resume rollout seed moved: {manifest.rollout_seed!r} != {rollout_seed!r}"
        )
    actual = _canonical(manifest.params)
    expected = _canonical(frozen_params)
    moved = {
        key: (actual.get(key), value) for key, value in expected.items() if actual.get(key) != value
    }
    if moved:
        raise RuntimeError(f"resume execution plan moved: {moved}")


def _validate_append_only_file(path: Path, *, digest: str, committed_size: int) -> bool:
    payload = normalized_file_bytes(path)
    if hashlib.sha256(payload).hexdigest() == digest:
        return False
    if (
        len(payload) < committed_size
        or hashlib.sha256(payload[:committed_size]).hexdigest() != digest
    ):
        raise RuntimeError(f"resume file was edited rather than appended: {path.name}")
    suffix = payload[committed_size:]
    if not suffix or not suffix.endswith(b"\n"):
        raise RuntimeError(f"resume file has a torn append: {path.name}")
    try:
        for line in suffix.splitlines():
            json.loads(line)
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError(f"resume file has a malformed append: {path.name}") from exc
    return True


def load_appendable_manifest(
    run_id: str,
    runs_dir: Path,
    *,
    appendable_artifact_prefixes: tuple[str, ...] | None = None,
):
    """Load a production manifest while proving any hash drift is append-only.

    This is intentionally restricted to paid corpus runners, which immediately reconcile
    trace/sidecar keys before they may resume. Generic analysis continues to use strict load().
    """
    from lab.manifest import RunManifest

    path = RunManifest.path_for(run_id, runs_dir)
    if not path.exists():
        raise FileNotFoundError(path)
    manifest = RunManifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    manifest.verify_qualification_authority()
    cell_hashes = dict(manifest.cell_file_hashes)
    artifact_hashes = dict(manifest.artifact_file_hashes)
    cell_sizes = dict(manifest.cell_file_sizes)
    artifact_sizes = dict(manifest.artifact_file_sizes)
    if set(cell_hashes) != set(manifest.cell_files):
        raise RuntimeError("appendable manifest cell files are not exactly hash-bound")
    if set(cell_sizes) != set(cell_hashes) or set(artifact_sizes) != set(artifact_hashes):
        raise RuntimeError("appendable manifest lacks committed file-size checkpoints")
    for name, digest in cell_hashes.items():
        appended = _validate_append_only_file(
            runs_dir / name, digest=digest, committed_size=cell_sizes[name]
        )
        if appended and appendable_artifact_prefixes is not None:
            raise RuntimeError(f"resume file was appended outside its WAL contract: {name}")
    for name, digest in artifact_hashes.items():
        appended = _validate_append_only_file(
            runs_dir / name, digest=digest, committed_size=artifact_sizes[name]
        )
        if (
            appended
            and appendable_artifact_prefixes is not None
            and not name.startswith(appendable_artifact_prefixes)
        ):
            raise RuntimeError(f"resume file was appended outside its WAL contract: {name}")
    return manifest


def recover_corpus_append(
    manifest, *, runs_dir: Path, run_id: str, template_id: str | None = None
) -> None:
    """Promote only fully valid, planned, paired production trace/sidecar suffixes."""
    cell_prefix = f"teacher_{run_id}_"
    sidecar_prefix = f"teacher_stream_{run_id}_"
    artifacts = {name for name, _digest in manifest.artifact_file_hashes}
    expected_by_template = manifest.params.get("expected_rollout_keys")
    if not isinstance(expected_by_template, dict) or not expected_by_template:
        raise RuntimeError("corpus resume lacks a frozen expected-rollout ledger")
    for cell_name in manifest.cell_files:
        if not cell_name.startswith(cell_prefix) or not cell_name.endswith(".jsonl"):
            raise RuntimeError(f"unexpected corpus resume cell name: {cell_name}")
        slug = cell_name[len(cell_prefix) : -len(".jsonl")]
        matching_templates = [
            name
            for name in expected_by_template
            if isinstance(name, str) and name.split(".")[-1] == slug
        ]
        if len(matching_templates) != 1:
            raise RuntimeError(f"corpus resume cannot bind cell {slug!r} to one template")
        cell_template_id = matching_templates[0]
        if template_id is not None and cell_template_id != template_id:
            continue
        raw_expected = expected_by_template[cell_template_id]
        if not isinstance(raw_expected, list):
            raise RuntimeError(f"expected rollout ledger is malformed for {cell_template_id}")
        expected_keys = []
        for key in raw_expected:
            if (
                not isinstance(key, list)
                or len(key) != 2
                or not isinstance(key[0], str)
                or isinstance(key[1], bool)
                or not isinstance(key[1], int)
                or key[1] < 0
            ):
                raise RuntimeError(f"expected rollout ledger is malformed for {cell_template_id}")
            expected_keys.append((key[0], key[1]))
        if len(expected_keys) != len(set(expected_keys)):
            raise RuntimeError(f"expected rollout ledger has duplicate keys for {cell_template_id}")
        sidecar_name = f"{sidecar_prefix}{slug}.jsonl"
        if sidecar_name not in artifacts:
            raise RuntimeError(f"corpus resume lacks sidecar checkpoint for {cell_name}")
        trace_lines = [
            line
            for line in (runs_dir / cell_name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        trace_rows = [json.loads(line) for line in trace_lines]
        sidecar_rows = [
            json.loads(line)
            for line in (runs_dir / sidecar_name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        trace_seen: Counter[str] = Counter()
        trace_keys = []
        for index, row in enumerate(trace_rows):
            try:
                record = TraceRecord.model_validate_json(trace_lines[index])
            except ValueError as exc:
                raise RuntimeError(f"corpus trace row is invalid in {cell_name}: {exc}") from exc
            if (
                record.template_id != cell_template_id
                or record.execution_mode != ExecutionMode.PRODUCTION.value
                or record.admission_digest != manifest.resolved_qualification_closure_hash
            ):
                raise RuntimeError(f"corpus trace provenance moved in {cell_name}; refuse resume")
            if (
                record.verdict is None
                or (record.outcome is not None and record.outcome.claim_excluded)
                or (record.template_id == "lift.pairwise2_118house" and record.outcome is None)
            ):
                raise RuntimeError(
                    f"corpus trace contains an unqualified or incident outcome in {cell_name}"
                )
            instance_id = record.instance_id
            trace_keys.append((instance_id, trace_seen[instance_id]))
            trace_seen[instance_id] += 1
        sidecar_keys = []
        for index, row in enumerate(sidecar_rows):
            if row.get("run_id") != run_id:
                raise RuntimeError(f"corpus sidecar run_id moved in {sidecar_name}")
            if row.get("template_id") != cell_template_id:
                raise RuntimeError(f"corpus sidecar template moved in {sidecar_name}")
            if not isinstance(row.get("message_stream"), list):
                raise RuntimeError(f"corpus sidecar message stream is malformed in {sidecar_name}")
            if not isinstance(row.get("passed"), bool):
                raise RuntimeError(f"corpus sidecar verdict is malformed in {sidecar_name}")
            trace = TraceRecord.model_validate_json(trace_lines[index])
            if trace.verdict is None:
                raise RuntimeError(f"corpus trace verdict is unavailable in {cell_name}")
            if (
                row["passed"] != trace.verdict.passed
                or row.get("result_subtype") != trace.result_subtype
                or row.get("trace_row_sha256")
                != hashlib.sha256(trace_lines[index].encode("utf-8")).hexdigest()
                or trace.message_stream_sha256 is None
                or row.get("message_stream_sha256") != trace.message_stream_sha256
                or message_stream_sha256(row["message_stream"]) != trace.message_stream_sha256
            ):
                raise RuntimeError(f"corpus trace/sidecar semantics disagree in {sidecar_name}")
            key = (row.get("instance_id"), row.get("rep"))
            if (
                not isinstance(key[0], str)
                or isinstance(key[1], bool)
                or not isinstance(key[1], int)
            ):
                raise RuntimeError(f"corpus sidecar key is malformed in {sidecar_name}")
            sidecar_keys.append(key)
        if trace_keys != sidecar_keys or len(sidecar_keys) != len(set(sidecar_keys)):
            raise RuntimeError(
                f"torn corpus append for {slug}: trace and sidecar keys disagree; "
                "do not discard or rerun rows under this run_id"
            )
        if trace_keys != expected_keys[: len(trace_keys)]:
            raise RuntimeError(
                f"corpus append for {slug} is not an exact prefix of the frozen rollout plan"
            )
        manifest.add_cell(runs_dir / cell_name, runs_dir)
        manifest.add_artifact(runs_dir / sidecar_name, runs_dir)
