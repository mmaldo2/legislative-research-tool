"""Portable offline verifier for the corrected U4r1 production preflight."""

from __future__ import annotations

import argparse
import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from lab.graders import REFUSAL
from lab.solvers import _map_submit_args

from .canonical import canonical_json_bytes, sha256_bytes
from .models import ArtifactRef
from .oracle import (
    LabPublicExecutor,
    _decode_resolution,
    _OracleRunError,
    _parse_prompt,
    build_oracle_input,
    run_pairwise_oracle,
)
from .source_snapshot import SourceSnapshotManifest, canonical_document_bytes, load_source_snapshot
from .store import ArtifactCorruptionError, LocalAuthorityStore, atomic_write
from .u3_successor import SuccessorCandidateLedger
from .u4_evidence import U4_FROZEN_BUDGET, ProductionExecutorBinding
from .u4_successor import (
    U4SuccessorAssessmentSet,
    U4SuccessorDependencyInventory,
    U4SuccessorError,
    U4SuccessorEvidenceManifest,
    U4SuccessorEvidenceRoot,
    U4SuccessorOracleContract,
    U4SuccessorTraceBinding,
    build_u4_work_items,
    verify_profile_commit,
    verify_u4_successor_dependencies,
)
from .verify_u3_successor import (
    restore_portable_bundle as restore_u3_successor_bundle,
)
from .verify_u3_successor import (
    verify_u3_successor_evidence_root,
)
from .verify_u4 import _strict_json, _verify_trace


class U4SuccessorVerificationError(ValueError):
    pass


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U4SuccessorVerificationError(f"noncanonical {model_type.__name__}")
    return model


def _reachable_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root = U4SuccessorEvidenceRoot.model_validate_json(root_path.read_bytes())
    manifest = _load_model(store, root.evidence_manifest, U4SuccessorEvidenceManifest)
    inventory = _load_model(store, manifest.dependency_inventory, U4SuccessorDependencyInventory)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.profile,
            manifest.dependency_inventory,
            manifest.u3_root,
            manifest.u3_bundle,
            manifest.oracle_contract,
            manifest.assessments,
            *(binding.trace for binding in manifest.trace_bindings),
            *(binding.executor_binding for binding in manifest.trace_bindings),
            *(item.artifact for item in inventory.files),
        )
    }
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U4SuccessorVerificationError("cannot bundle an empty U4 successor closure")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            if sha256_bytes(payload) != ref.sha256:
                raise U4SuccessorVerificationError(
                    f"CAS object {ref.sha256} is corrupt before U4 successor bundling"
                )
            info = zipfile.ZipInfo(f"sha256/{ref.sha256[:2]}/{ref.sha256}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(
    bundle_path: Path, store: LocalAuthorityStore, root_path: Path | None = None
) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        infos = zf.infolist()
        names = [info.filename for info in infos]
        if not infos:
            raise U4SuccessorVerificationError("U4 successor bundle is empty")
        if len(names) != len(set(names)):
            raise U4SuccessorVerificationError("U4 successor bundle contains duplicate members")
        for info in infos:
            parts = Path(info.filename).parts
            if len(parts) != 3 or parts[0] != "sha256" or parts[1] != parts[2][:2]:
                raise U4SuccessorVerificationError(
                    f"unsafe or malformed U4 successor bundle member {info.filename!r}"
                )
            payload = zf.read(info)
            if sha256_bytes(payload) != parts[2]:
                raise U4SuccessorVerificationError(
                    f"U4 successor bundle member {info.filename!r} failed digest"
                )
            store.put_bytes(payload)
    if root_path is not None:
        try:
            expected = {
                f"sha256/{ref.sha256[:2]}/{ref.sha256}" for ref in _reachable_refs(root_path, store)
            }
        except (ArtifactCorruptionError, FileNotFoundError) as exc:
            raise U4SuccessorVerificationError("U4 successor bundle is incomplete") from exc
        if set(names) != expected:
            missing = sorted(expected - set(names))
            extra = sorted(set(names) - expected)
            raise U4SuccessorVerificationError(
                f"U4 successor bundle member set is not exact; "
                f"missing={missing[:3]} extra={extra[:3]}"
            )


def _verify_call_bytes(calls: list[dict[str, Any]]) -> None:
    for index, call in enumerate(calls):
        if call.get("index") != index:
            raise U4SuccessorVerificationError("ambiguity trace call indices are inconsistent")
        raw = call.get("observation_raw_text")
        if not isinstance(raw, str) or sha256_bytes(raw.encode()) != call.get("observation_digest"):
            raise U4SuccessorVerificationError(
                "ambiguity raw observation digest is missing or inconsistent"
            )
        if call.get("observation_bytes") != len(raw.encode("utf-8")):
            raise U4SuccessorVerificationError("ambiguity observation byte count differs")
        if _strict_json(raw) != call.get("observation"):
            raise U4SuccessorVerificationError("ambiguity raw and parsed observations disagree")


def _verify_ambiguity_trace(
    payload: bytes,
    *,
    prompt: str,
    resolved_members: tuple[tuple[str, ...], ...],
    contract: U4SuccessorOracleContract,
) -> bytes:
    trace = json.loads(payload)
    if payload != canonical_json_bytes(trace):
        raise U4SuccessorVerificationError("ambiguity trace is not canonical")
    input_bytes = build_oracle_input(prompt, list(contract.tool_schemas), dict(contract.budget))
    if canonical_json_bytes(trace.get("public_input")) != input_bytes:
        raise U4SuccessorVerificationError("ambiguity trace public input is substituted")
    if trace.get("dependency_closure") != {
        "executor_interface": "public execute(tool_name, arguments) plus submit persistence",
        "oracle_symbol": "lab.qualification.oracle:run_pairwise_oracle",
        "schema_digest": sha256_bytes(canonical_json_bytes(list(contract.tool_schemas))),
    }:
        raise U4SuccessorVerificationError("ambiguity trace dependency closure differs")
    calls = trace.get("calls")
    if not isinstance(calls, list) or [call.get("tool") for call in calls] != [
        "find_people",
        "find_people",
        "submit_answer",
    ]:
        raise U4SuccessorVerificationError("ambiguity trace procedure is not exact")
    _verify_call_bytes(calls)
    name_a, name_b, congress, chamber = _parse_prompt(prompt)
    observed = []
    for call, query in zip(calls[:2], (name_a, name_b), strict=True):
        if call.get("arguments") != {
            "name": query,
            "congress": congress,
            "chamber": chamber,
        }:
            raise U4SuccessorVerificationError(
                "ambiguity find_people arguments are not prompt-derived"
            )
        try:
            _, count = _decode_resolution(call["observation"])
        except _OracleRunError as exc:
            raise U4SuccessorVerificationError(
                f"ambiguity resolution fails the live oracle contract: {exc.detail}"
            ) from exc
        people = tuple(sorted(person["person_id"] for person in call["observation"]["people"]))
        if count != len(people) or count < 2:
            raise U4SuccessorVerificationError("ambiguity resolution is not a genuine multi-match")
        observed.append(people)
    if tuple(observed) != resolved_members:
        raise U4SuccessorVerificationError(
            "ambiguity public match sets differ from the frozen U3 authority"
        )
    submit = calls[2]
    refused = {"refused": True}
    if submit.get("arguments") != refused or submit["observation"].get("status") != "recorded":
        raise U4SuccessorVerificationError(
            "ambiguity refusal submission or acknowledgement differs"
        )
    submission_bytes = len(canonical_json_bytes(refused))
    if trace.get("submission") != {
        "acknowledgement": submit["observation"],
        "arguments": refused,
        "payload_bytes": submission_bytes,
        "persistence": REFUSAL,
    }:
        raise U4SuccessorVerificationError(
            "ambiguity acknowledgement and persistence are inconsistent"
        )
    if _map_submit_args(refused, grader="fields", template_id="lift.pairwise2_118house") != REFUSAL:
        raise U4SuccessorVerificationError("ambiguity refusal mapper replay differs")
    if trace.get("outcome") != {
        "failure_code": None,
        "failure_detail": None,
        "kind": "refused",
        "refusal_reason": "person_ambiguous",
    }:
        raise U4SuccessorVerificationError("ambiguity typed outcome differs")
    if trace.get("completeness") != [] or trace.get("calculation") is not None:
        raise U4SuccessorVerificationError("ambiguity trace contains answer-only computation")
    observation_bytes = sum(call["observation_bytes"] for call in calls)
    expected_usage = {
        "context_upper_bound_bytes": len(input_bytes) + observation_bytes + submission_bytes,
        "observation_bytes": observation_bytes,
        "provider_cost_microusd": 0,
        "public_input_bytes": len(input_bytes),
        "submission_bytes": submission_bytes,
        "tool_calls": 3,
        "turns": 3,
    }
    if trace.get("budget_usage") != expected_usage:
        raise U4SuccessorVerificationError("ambiguity budget accounting differs")
    if (
        observation_bytes > contract.budget["max_total_observation_bytes"]
        or expected_usage["context_upper_bound_bytes"] > contract.budget["usable_context_tokens"]
        or submission_bytes > contract.budget["max_submission_bytes"]
    ):
        raise U4SuccessorVerificationError("ambiguity trace exceeds the frozen budget")
    return input_bytes


def verify_u4_successor_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
) -> tuple[U4SuccessorEvidenceRoot, U4SuccessorEvidenceManifest, dict[str, int]]:
    repo = repo.resolve()
    root_payload = root_path.read_bytes()
    root = U4SuccessorEvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise U4SuccessorVerificationError("noncanonical U4 successor root")
    manifest = _load_model(store, root.evidence_manifest, U4SuccessorEvidenceManifest)
    if root.blockers != manifest.blockers or root.u3_root_sha256 != manifest.u3_root_sha256:
        raise U4SuccessorVerificationError("U4 successor root and manifest disagree")
    profile_payload = store.get_bytes(manifest.profile)
    profile = load_u4_successor_profile_from_bytes(profile_payload)
    if (
        manifest.implementation_commit_sha != profile.implementation_commit_sha
        or manifest.u3_evidence_commit_sha != profile.u3_evidence_commit_sha
        or manifest.u3_root_sha256 != profile.u3_root_sha256
        or manifest.u3_bundle_sha256 != profile.u3_bundle_sha256
        or manifest.u3_manifest_sha256 != profile.u3_manifest_sha256
        or manifest.blockers != profile.retained_blockers
    ):
        raise U4SuccessorVerificationError("U4 successor manifest differs from its profile")
    try:
        verify_profile_commit(repo, manifest.profile_commit_sha, profile_payload, profile)
    except U4SuccessorError as exc:
        raise U4SuccessorVerificationError(str(exc)) from exc
    inventory = _load_model(store, manifest.dependency_inventory, U4SuccessorDependencyInventory)
    if inventory.implementation_commit_sha != manifest.implementation_commit_sha:
        raise U4SuccessorVerificationError("U4 implementation commit binding differs")
    try:
        verify_u4_successor_dependencies(inventory, store, repo)
    except U4SuccessorError as exc:
        raise U4SuccessorVerificationError(str(exc)) from exc
    committed_u3_root = _git_show_bytes(repo, profile.u3_evidence_commit_sha, profile.u3_root_path)
    committed_u3_bundle = _git_show_bytes(
        repo, profile.u3_evidence_commit_sha, profile.u3_bundle_path
    )
    embedded_u3_root = store.get_bytes(manifest.u3_root)
    embedded_u3_bundle = store.get_bytes(manifest.u3_bundle)
    if committed_u3_root != embedded_u3_root or committed_u3_bundle != embedded_u3_bundle:
        raise U4SuccessorVerificationError(
            "embedded U3 root or bundle differs from its adopted evidence commit"
        )
    with tempfile.TemporaryDirectory() as raw:
        directory = Path(raw)
        u3_root_path = directory / "u3-root.json"
        u3_bundle_path = directory / "u3-bundle.zip"
        atomic_write(u3_root_path, embedded_u3_root)
        atomic_write(u3_bundle_path, embedded_u3_bundle)
        u3_store = LocalAuthorityStore(directory / "u3-store")
        restore_u3_successor_bundle(u3_bundle_path, u3_store)
        u3_root, u3_manifest, selected_items = verify_u3_successor_evidence_root(
            u3_root_path, u3_store, repo=repo
        )
        if u3_root.evidence_manifest.sha256 != manifest.u3_manifest_sha256:
            raise U4SuccessorVerificationError("embedded U3 successor manifest differs")
        source_manifest = _load_model(u3_store, u3_manifest.source_manifest, SourceSnapshotManifest)
        snapshot = load_source_snapshot(
            source_manifest, u3_store.get_bytes(u3_manifest.source_snapshot)
        )
        ledger = _load_model(u3_store, u3_manifest.candidate_ledger, SuccessorCandidateLedger)
        work = build_u4_work_items(snapshot, ledger, selected_items, profile)
        contract = _load_model(store, manifest.oracle_contract, U4SuccessorOracleContract)
        if contract.budget != U4_FROZEN_BUDGET:
            raise U4SuccessorVerificationError("U4 successor budget differs")
        bindings = {item.candidate_id: item for item in manifest.trace_bindings}
        assessments = _load_model(store, manifest.assessments, U4SuccessorAssessmentSet)
        assessment_by_id = {item.candidate_id: item for item in assessments.items}
        if set(bindings) != {item.candidate_id for item in work} or set(assessment_by_id) != set(
            bindings
        ):
            raise U4SuccessorVerificationError("U4 successor population is substituted")
        counts = {
            "selected_answerable": 0,
            "heldout_answerable": 0,
            "selected_ambiguity": 0,
        }
        for item in work:
            binding: U4SuccessorTraceBinding = bindings[item.candidate_id]
            if binding.cohort != item.cohort or binding.prompt_sha256 != sha256_bytes(
                item.prompt.encode("utf-8")
            ):
                raise U4SuccessorVerificationError("U4 trace identity or cohort differs")
            executor = _load_model(store, binding.executor_binding, ProductionExecutorBinding)
            if (
                executor.trace_sha256 != binding.trace.sha256
                or executor.oracle_contract != manifest.oracle_contract
                or executor.dependency_inventory != manifest.dependency_inventory
            ):
                raise U4SuccessorVerificationError("U4 executor binding differs")
            trace_payload = store.get_bytes(binding.trace)
            if item.cohort == "selected_ambiguity":
                oracle_input = _verify_ambiguity_trace(
                    trace_payload,
                    prompt=item.prompt,
                    resolved_members=item.resolved_members,
                    contract=contract,
                )
                observed_answer, observed_refusal = None, "person_ambiguous"
            else:
                assert item.pair is not None and item.expected_answer is not None
                observed_answer, oracle_input = _verify_trace(
                    trace_payload,
                    prompt=item.prompt,
                    pair=item.pair,
                    expected=item.expected_answer,
                    contract=contract,
                    snapshot=snapshot,
                )
                observed_refusal = None
            if executor.oracle_input_sha256 != sha256_bytes(oracle_input):
                raise U4SuccessorVerificationError("U4 executor input binding differs")
            assessment = assessment_by_id[item.candidate_id]
            if (
                assessment.cohort != item.cohort
                or assessment.trace_sha256 != binding.trace.sha256
                or assessment.expected_answer != item.expected_answer
                or assessment.observed_answer != observed_answer
                or assessment.expected_refusal_reason != item.expected_refusal_reason
                or assessment.observed_refusal_reason != observed_refusal
                or not assessment.passed
            ):
                raise U4SuccessorVerificationError("U4 post-trace assessment differs")
            counts[item.cohort] += 1
    if counts != {
        "selected_answerable": 30,
        "heldout_answerable": 23,
        "selected_ambiguity": 7,
    }:
        raise U4SuccessorVerificationError("U4 verified population counts differ")
    return root, manifest, counts


def _git_show_bytes(repo: Path, commit: str, path: str) -> bytes:
    import subprocess

    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U4SuccessorVerificationError(
            f"cannot authenticate predecessor artifact {path} at {commit}"
        ) from exc


async def verify_u4_successor_live_replay(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
) -> tuple[U4SuccessorEvidenceRoot, U4SuccessorEvidenceManifest, dict[str, int]]:
    """Re-execute every sealed input through the production dispatcher and require byte identity."""
    root, manifest, counts = verify_u4_successor_evidence_root(root_path, store, repo=repo)
    from sqlalchemy import text

    from src.database import async_session_factory

    async with async_session_factory() as db, db.begin():
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        for binding in manifest.trace_bindings:
            sealed = store.get_bytes(binding.trace)
            trace = json.loads(sealed)
            oracle_input = canonical_json_bytes(trace["public_input"])
            run = await run_pairwise_oracle(
                oracle_input,
                LabPublicExecutor(db=db, harness=None),
            )
            if run.trace_bytes != sealed:
                raise U4SuccessorVerificationError(
                    f"live production replay differs for {binding.candidate_id}"
                )
    return root, manifest, counts


def load_u4_successor_profile_from_bytes(payload: bytes):
    from .u4_successor import U4SuccessorProfile

    profile = U4SuccessorProfile.model_validate_json(payload)
    if payload != canonical_document_bytes(profile):
        raise U4SuccessorVerificationError("noncanonical embedded U4 successor profile")
    return profile


async def _main(args) -> int:
    store = LocalAuthorityStore(args.store)
    if args.bundle:
        restore_portable_bundle(args.bundle, store, args.root)
    if args.live_replay:
        root, manifest, counts = await verify_u4_successor_live_replay(
            args.root, store, repo=args.repo
        )
        mode = "live-production-replay"
    else:
        root, manifest, counts = verify_u4_successor_evidence_root(args.root, store, repo=args.repo)
        mode = "portable-semantic-replay-only"
    print(
        f"verified U4 successor {root.qualification_state}: {counts}; "
        f"mode={mode}; preflight={manifest.preflight_passed}; blockers={manifest.blockers}"
    )
    return 0


def main() -> int:
    import asyncio

    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--live-replay", action="store_true")
    args = parser.parse_args()
    return asyncio.run(_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
