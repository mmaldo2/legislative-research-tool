"""Portable, database-free verifier for the append-only U4 evidence closure."""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from lab.solvers import _map_submit_args

from .canonical import canonical_json_bytes, sha256_bytes
from .models import ArtifactRef
from .oracle import (
    _decode_positions,
    _decode_resolution,
    _OracleRunError,
    build_oracle_input,
)
from .source_snapshot import (
    CandidateDisposition,
    CandidateLedger,
    SourceSnapshotManifest,
    canonical_document_bytes,
    load_source_snapshot,
    verify_phase1_evidence_root,
)
from .store import LocalAuthorityStore
from .u4_evidence import (
    PUBLIC_PREFLIGHT_BLOCKER,
    U4_DEPENDENCY_PATHS,
    U4_FROZEN_BUDGET,
    U4_PRODUCTION_SYMBOLS,
    U4_PROHIBITED_ORACLE_IMPORTS,
    ProductionExecutorBinding,
    SyntheticChallengeSuite,
    U4AssessmentSet,
    U4DependencyInventory,
    U4EvidenceManifest,
    U4EvidenceRoot,
    U4OracleContract,
    U4VerificationReport,
)
from .verify_u3 import _reachable_refs as u3_reachable_refs

U4_AUTHORITY_COMMIT = "f8bc31f69d461ab58ddcfb9eecdf4d830f6a6e28"


class U4VerificationError(ValueError):
    pass


_PROMPT_PAIR = re.compile(
    r"^Across the roll-call votes on bills and resolutions in the 118th House of "
    r"Representatives \(any question type\), on how many did both "
    r"(?P<a>(?:Rep|Del|Rescom)\. .+?\[[^\]]+\]) and "
    r"(?P<b>(?:Rep|Del|Rescom)\. .+?\[[^\]]+\]) vote yea or nay "
    r"\(shared_events\), and on how many of those did they vote the same way "
    r"\(agreements\)\?$"
)


def _prompt_queries(prompt: str) -> tuple[str, str]:
    match = _PROMPT_PAIR.fullmatch(prompt)
    if match is None:
        raise U4VerificationError("frozen prompt does not match the pairwise2 public contract")
    return tuple(
        re.sub(r"\s*\[[^\]]+\]\s*$", "", match.group(key)).split(". ", 1)[1] for key in ("a", "b")
    )


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U4VerificationError(f"noncanonical {model_type.__name__} authority bytes")
    return model


def _u3_root_path(
    store: LocalAuthorityStore, manifest: U4EvidenceManifest, directory: Path
) -> Path:
    path = directory / "u3-root.json"
    path.write_bytes(store.get_bytes(manifest.u3_root))
    return path


def _reachable_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root = U4EvidenceRoot.model_validate_json(root_path.read_bytes())
    manifest = _load_model(store, root.evidence_manifest, U4EvidenceManifest)
    inventory = _load_model(store, manifest.dependency_inventory, U4DependencyInventory)
    synthetic = _load_model(store, manifest.synthetic_challenges, SyntheticChallengeSuite)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.u3_root,
            manifest.oracle_contract,
            manifest.dependency_inventory,
            manifest.assessments,
            manifest.synthetic_challenges,
            *(binding.trace for binding in manifest.trace_bindings),
            *(binding.executor_binding for binding in manifest.trace_bindings),
            *(item.artifact for item in inventory.files),
            *(item.fixture for item in synthetic.records),
            *(item.trace for item in synthetic.records),
        )
    }
    with tempfile.TemporaryDirectory() as raw:
        u3_root = _u3_root_path(store, manifest, Path(raw))
        refs.update({ref.sha256: ref for ref in u3_reachable_refs(u3_root, store)})
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U4VerificationError("cannot bundle an empty U4 closure")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            name = f"sha256/{ref.sha256[:2]}/{ref.sha256}"
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(
    bundle_path: Path, store: LocalAuthorityStore, root_path: Path | None = None
) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        infos = zf.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise U4VerificationError("U4 bundle contains duplicate members")
        for info in infos:
            parts = Path(info.filename).parts
            if len(parts) != 3 or parts[0] != "sha256" or parts[1] != parts[2][:2]:
                raise U4VerificationError(f"unsafe or malformed U4 bundle member {info.filename!r}")
            payload = zf.read(info)
            if sha256_bytes(payload) != parts[2]:
                raise U4VerificationError(f"U4 bundle member {info.filename!r} failed digest")
            store.put_bytes(payload)
    if root_path is not None:
        expected = {
            f"sha256/{ref.sha256[:2]}/{ref.sha256}" for ref in _reachable_refs(root_path, store)
        }
        if set(names) != expected:
            missing = sorted(expected - set(names))
            extra = sorted(set(names) - expected)
            raise U4VerificationError(
                f"U4 bundle member set is not exact; missing={missing[:3]} extra={extra[:3]}"
            )


def _votes(snapshot, person_id: str) -> list[tuple[str, str]]:
    return sorted(
        (row["values"]["vote_event_id"], row["values"]["option"])
        for row in snapshot.vote_rows_for_person(person_id)
    )


def _gold(snapshot, pair: tuple[str, str]) -> dict[str, int]:
    a, b = dict(_votes(snapshot, pair[0])), dict(_votes(snapshot, pair[1]))
    shared = sorted(
        event_id
        for event_id in a.keys() & b.keys()
        if a[event_id] in {"yea", "nay"} and b[event_id] in {"yea", "nay"}
    )
    return {
        "agreements": sum(a[event_id] == b[event_id] for event_id in shared),
        "shared_events": len(shared),
    }


def _heldout_prompt(snapshot, pair: tuple[str, str]) -> str:
    a, b = (snapshot.row("people", person_id)["name"] for person_id in pair)
    return (
        "Across the roll-call votes on bills and resolutions in the 118th House of "
        f"Representatives (any question type), on how many did both {a} and {b} vote yea or nay "
        "(shared_events), and on how many of those did they vote the same way (agreements)?"
    )


def _strict_json(text: str) -> dict[str, Any]:
    def hook(pairs):
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise U4VerificationError("trace raw observation contains duplicate JSON keys")
        return dict(pairs)

    value = json.loads(text, object_pairs_hook=hook)
    if not isinstance(value, dict):
        raise U4VerificationError("trace raw observation is not an object")
    return value


def _position_rows(call: dict[str, Any], person_id: str) -> list[tuple[str, str]]:
    try:
        decoded, _ = _decode_positions(
            call["observation"],
            person_id=person_id,
            congress="118",
            chamber="house",
        )
    except _OracleRunError as exc:
        raise U4VerificationError(
            f"position observation fails the live oracle contract: {exc.detail}"
        ) from exc
    return sorted(decoded.items())


def _verify_trace(
    payload: bytes,
    *,
    prompt: str,
    pair: tuple[str, str],
    expected: dict[str, int],
    contract: U4OracleContract,
    snapshot,
) -> tuple[dict[str, int], bytes]:
    trace = json.loads(payload)
    if payload != canonical_json_bytes(trace):
        raise U4VerificationError("oracle trace bytes are not canonical")
    public_input = trace.get("public_input")
    input_bytes = build_oracle_input(prompt, list(contract.tool_schemas), dict(contract.budget))
    if canonical_json_bytes(public_input) != input_bytes:
        raise U4VerificationError("oracle trace public input is substituted")
    if trace.get("dependency_closure") != {
        "executor_interface": "public execute(tool_name, arguments) plus submit persistence",
        "oracle_symbol": "lab.qualification.oracle:run_pairwise_oracle",
        "schema_digest": sha256_bytes(canonical_json_bytes(list(contract.tool_schemas))),
    }:
        raise U4VerificationError("oracle trace dependency closure is inconsistent")
    calls = trace.get("calls")
    if not isinstance(calls, list) or [call.get("tool") for call in calls] != [
        "find_people",
        "find_people",
        "get_member_vote_positions",
        "get_member_vote_positions",
        "submit_answer",
    ]:
        raise U4VerificationError("oracle trace call procedure is not exact")
    queries = _prompt_queries(prompt)
    for index, call in enumerate(calls):
        if call.get("index") != index:
            raise U4VerificationError("oracle trace call indices are inconsistent")
        raw = call.get("observation_raw_text")
        if not isinstance(raw, str) or sha256_bytes(raw.encode()) != call.get("observation_digest"):
            raise U4VerificationError("raw observation digest is missing or inconsistent")
        if call.get("observation_bytes") != len(raw.encode("utf-8")):
            raise U4VerificationError("oracle observation byte accounting is inconsistent")
        if _strict_json(raw) != call.get("observation"):
            raise U4VerificationError("raw and parsed observations disagree")
    for call, query in zip(calls[:2], queries, strict=True):
        if call.get("arguments") != {"name": query, "congress": "118", "chamber": "house"}:
            raise U4VerificationError("find_people arguments are not prompt-derived and exact")
        try:
            _, count = _decode_resolution(call["observation"])
        except _OracleRunError as exc:
            raise U4VerificationError(
                f"find_people observation fails the live oracle contract: {exc.detail}"
            ) from exc
        if count != 1:
            raise U4VerificationError("answerable trace resolution is not exactly unique")
    resolved = tuple(call["observation"]["people"][0]["person_id"] for call in calls[:2])
    if resolved != pair:
        raise U4VerificationError("prompt resolution differs from frozen candidate")
    for call, person_id in zip(calls[2:4], pair, strict=True):
        if call.get("arguments") != {
            "person_id": person_id,
            "congress": "118",
            "chamber": "house",
        }:
            raise U4VerificationError("position call used a hidden or substituted ID")
        if _position_rows(call, person_id) != _votes(snapshot, person_id):
            raise U4VerificationError("position payload is incomplete against frozen U3 source")
    expected_completeness = [
        {
            "declared_count": call["observation"]["count"],
            "decoded_count": len(call["observation"]["rows"]),
            "person_id": person_id,
            "query_identity_matches": True,
            "structural_single_response_complete": True,
            "unique_event_ids": True,
        }
        for call, person_id in zip(calls[2:4], pair, strict=True)
    ]
    if trace.get("completeness") != expected_completeness:
        raise U4VerificationError("oracle completeness certificate is inconsistent")
    if trace.get("calculation") != {
        "agreements": expected["agreements"],
        "eligible_options": ["nay", "yea"],
        "shared_events": expected["shared_events"],
    }:
        raise U4VerificationError("oracle calculation differs from independent replay")
    submit = calls[4]
    if submit.get("arguments") != expected:
        raise U4VerificationError("submitted answer differs from independent replay")
    if submit["observation"].get("status") != "recorded":
        raise U4VerificationError("submission acknowledgement is not recorded")
    submission_bytes = len(canonical_json_bytes(expected))
    if trace.get("submission") != {
        "acknowledgement": submit["observation"],
        "arguments": expected,
        "payload_bytes": submission_bytes,
        "persistence": expected,
    }:
        raise U4VerificationError("submission wrapper, acknowledgement, or persistence disagrees")
    mapped = _map_submit_args(
        submit["arguments"],
        grader="fields",
        template_id="lift.pairwise2_118house",
    )
    if mapped != expected or trace.get("outcome") != {
        "failure_code": None,
        "failure_detail": None,
        "kind": "answered",
        "refusal_reason": None,
    }:
        raise U4VerificationError("submission seam replay or outcome differs")
    observation_bytes = sum(call["observation_bytes"] for call in calls)
    expected_usage = {
        "context_upper_bound_bytes": len(input_bytes) + observation_bytes + submission_bytes,
        "observation_bytes": observation_bytes,
        "provider_cost_microusd": 0,
        "public_input_bytes": len(input_bytes),
        "submission_bytes": submission_bytes,
        "tool_calls": 5,
        "turns": 5,
    }
    if trace.get("budget_usage") != expected_usage:
        raise U4VerificationError("oracle budget usage is inconsistent")
    if (
        observation_bytes > contract.budget["max_total_observation_bytes"]
        or expected_usage["context_upper_bound_bytes"] > contract.budget["usable_context_tokens"]
        or submission_bytes > contract.budget["max_submission_bytes"]
        or expected_usage["provider_cost_microusd"] > contract.budget["max_budget_microusd"]
    ):
        raise U4VerificationError("oracle trace exceeds its declared budget")
    return expected, input_bytes


def _verify_dependencies(
    inventory: U4DependencyInventory,
    store: LocalAuthorityStore,
    repo: Path,
    *,
    authority_commit: str | None = U4_AUTHORITY_COMMIT,
) -> None:
    expected_paths = {
        *U4_DEPENDENCY_PATHS,
        "lab/runs/manifest_r5gate1.json",
        "lab/runs/round5_pairwise_payload_budget.json",
    }
    if {item.path for item in inventory.files} != expected_paths:
        raise U4VerificationError("U4 dependency inventory is partial or substituted")
    if inventory.production_symbols != U4_PRODUCTION_SYMBOLS:
        raise U4VerificationError("U4 production symbol policy is partial or substituted")
    if inventory.prohibited_oracle_imports != U4_PROHIBITED_ORACLE_IMPORTS:
        raise U4VerificationError("U4 prohibited-import policy is partial or substituted")
    for item in inventory.files:
        payload = store.get_bytes(item.artifact)
        if authority_commit is None:
            path = repo / item.path
            try:
                current = path.read_bytes()
            except OSError as exc:
                raise U4VerificationError(
                    f"U4 dependency {item.path!r} is missing or unreadable"
                ) from exc
        else:
            try:
                current = subprocess.run(
                    ["git", "show", f"{authority_commit}:{item.path}"],
                    cwd=repo,
                    check=True,
                    capture_output=True,
                ).stdout
            except (OSError, subprocess.CalledProcessError) as exc:
                raise U4VerificationError(
                    f"U4 dependency {item.path!r} is absent from authority commit"
                ) from exc
        if authority_commit is None:
            matches = current == payload
        else:
            matches = current.replace(b"\r\n", b"\n") == payload.replace(b"\r\n", b"\n")
        if not matches:
            raise U4VerificationError(f"U4 dependency {item.path!r} is stale or substituted")
    oracle_dependency = next(
        (item for item in inventory.files if item.path == "lab/qualification/oracle.py"), None
    )
    if oracle_dependency is None:
        raise U4VerificationError("oracle dependency is absent from the adopted inventory")
    try:
        oracle_source = store.get_bytes(oracle_dependency.artifact).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise U4VerificationError("adopted oracle dependency is not UTF-8 source") from exc
    imports = []
    for node in ast.walk(ast.parse(oracle_source)):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    for forbidden in inventory.prohibited_oracle_imports:
        if any(name == forbidden or name.startswith(forbidden + ".") for name in imports):
            raise U4VerificationError(f"oracle imports prohibited dependency {forbidden!r}")


def _verify_synthetic(
    suite: SyntheticChallengeSuite,
    store: LocalAuthorityStore,
    contract: U4OracleContract,
) -> int:
    required = {
        "synthetic-multiple-resolution-v1": "person_ambiguous",
        "synthetic-zero-resolution-v1": "person_not_found",
    }
    actual = {record.challenge_id: record.expected_refusal_reason for record in suite.records}
    if actual != required:
        raise U4VerificationError("synthetic refusal challenge classes are not exact")
    passed = 0
    for record in suite.records:
        fixture = json.loads(store.get_bytes(record.fixture))
        trace_payload = store.get_bytes(record.trace)
        trace = json.loads(trace_payload)
        if trace_payload != canonical_json_bytes(trace):
            raise U4VerificationError("synthetic trace is noncanonical")
        expected_input = build_oracle_input(
            fixture["prompt"], list(contract.tool_schemas), dict(contract.budget)
        )
        if canonical_json_bytes(trace.get("public_input")) != expected_input:
            raise U4VerificationError("synthetic trace public input differs from fixture")
        calls = trace.get("calls")
        if len(calls) != len(fixture["responses"]):
            raise U4VerificationError("synthetic trace response count differs from fixture")
        for call, response in zip(calls, fixture["responses"], strict=True):
            if (
                call.get("tool") != response["tool"]
                or call.get("arguments") != response["arguments"]
            ):
                raise U4VerificationError("synthetic trace call differs from fixture")
            if call.get("observation_raw_text") != response["result"]:
                raise U4VerificationError("synthetic raw observation differs from fixture")
        outcome = trace.get("outcome", {})
        counts = [call["observation"].get("count") for call in calls[:2]]
        derived_reason = (
            "person_ambiguous" if any(count > 1 for count in counts) else "person_not_found"
        )
        if (
            outcome.get("kind") != record.expected_outcome
            or outcome.get("refusal_reason") != record.expected_refusal_reason
            or derived_reason != record.expected_refusal_reason
            or not record.passed
        ):
            raise U4VerificationError("synthetic challenge outcome differs")
        if record.expected_outcome == "refused":
            passed += 1
    return passed


def verify_u4_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
    authority_commit: str | None = U4_AUTHORITY_COMMIT,
) -> tuple[U4EvidenceRoot, U4EvidenceManifest, U4VerificationReport]:
    root_payload = root_path.read_bytes()
    root = U4EvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise U4VerificationError("noncanonical U4 evidence root")
    manifest = _load_model(store, root.evidence_manifest, U4EvidenceManifest)
    if root.blockers != manifest.blockers:
        raise U4VerificationError("U4 root and manifest blockers disagree")
    with tempfile.TemporaryDirectory() as raw:
        u3_path = _u3_root_path(store, manifest, Path(raw))
        _, u3_manifest, selected_items = verify_phase1_evidence_root(u3_path, store)
    expected_blockers = tuple(
        blocker for blocker in u3_manifest.blockers if blocker != PUBLIC_PREFLIGHT_BLOCKER
    )
    if manifest.blockers != expected_blockers:
        raise U4VerificationError("U4 changed blockers beyond the production preflight")
    contract = _load_model(store, manifest.oracle_contract, U4OracleContract)
    if contract.budget != U4_FROZEN_BUDGET:
        raise U4VerificationError("U4 oracle budget differs from the frozen production contract")
    if contract.selected_population != 30 or contract.heldout_population != 23:
        raise U4VerificationError("U4 oracle contract population counts are not exact")
    inventory = _load_model(store, manifest.dependency_inventory, U4DependencyInventory)
    _verify_dependencies(inventory, store, repo.resolve(), authority_commit=authority_commit)
    assessments = _load_model(store, manifest.assessments, U4AssessmentSet)
    synthetic = _load_model(store, manifest.synthetic_challenges, SyntheticChallengeSuite)

    source_manifest = _load_model(store, u3_manifest.source_manifest, SourceSnapshotManifest)
    snapshot = load_source_snapshot(source_manifest, store.get_bytes(u3_manifest.source_snapshot))
    ledger = _load_model(store, u3_manifest.candidate_ledger, CandidateLedger)
    selected_by_id = {item["candidate_id"]: item for item in selected_items}
    expected_population = {}
    for entry in ledger.candidates:
        if entry.construction_class != "answerable_pair":
            continue
        pair = (entry.entity_tuple[0], entry.entity_tuple[1])
        if entry.disposition == CandidateDisposition.ACCEPTED:
            item = selected_by_id[entry.candidate_id]
            expected_population[entry.candidate_id] = (
                "selected",
                pair,
                item["prompt"],
                item["gold"],
            )
        elif entry.disposition == CandidateDisposition.NOT_SELECTED and entry.valid:
            expected_population[entry.candidate_id] = (
                "heldout",
                pair,
                _heldout_prompt(snapshot, pair),
                _gold(snapshot, pair),
            )
    bindings = {binding.candidate_id: binding for binding in manifest.trace_bindings}
    if set(bindings) != set(expected_population) or len(bindings) != 53:
        raise U4VerificationError("U4 selected/heldout population is partial or substituted")
    assessment_by_id = {item.candidate_id: item for item in assessments.items}
    if set(assessment_by_id) != set(expected_population):
        raise U4VerificationError("U4 assessment population is partial or substituted")

    counts = {"selected": 0, "heldout": 0}
    for candidate_id, (cohort, pair, prompt, expected) in expected_population.items():
        binding = bindings[candidate_id]
        if binding.cohort != cohort or binding.prompt_sha256 != sha256_bytes(prompt.encode()):
            raise U4VerificationError("U4 trace cohort or prompt binding differs")
        executor = _load_model(store, binding.executor_binding, ProductionExecutorBinding)
        if (
            executor.trace_sha256 != binding.trace.sha256
            or executor.oracle_contract != manifest.oracle_contract
            or executor.dependency_inventory != manifest.dependency_inventory
        ):
            raise U4VerificationError("production executor binding is fake or inconsistent")
        trace_payload = store.get_bytes(binding.trace)
        observed, oracle_input = _verify_trace(
            trace_payload,
            prompt=prompt,
            pair=pair,
            expected=expected,
            contract=contract,
            snapshot=snapshot,
        )
        if executor.oracle_input_sha256 != sha256_bytes(oracle_input):
            raise U4VerificationError("production executor input binding differs")
        assessment = assessment_by_id[candidate_id]
        if (
            assessment.cohort != cohort
            or assessment.trace_sha256 != binding.trace.sha256
            or assessment.expected != expected
            or assessment.observed != observed
            or not assessment.passed
        ):
            raise U4VerificationError("post-trace gold assessment differs from replay")
        counts[cohort] += 1
    if counts != {"selected": 30, "heldout": 23}:
        raise U4VerificationError("U4 production cohorts are not exact")
    synthetic_passed = _verify_synthetic(synthetic, store, contract)
    report = U4VerificationReport(
        selected_passed=30,
        heldout_passed=23,
        synthetic_refusals_passed=synthetic_passed,
        preflight_passed=True,
    )
    return root, manifest, report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    if args.bundle:
        restore_portable_bundle(args.bundle, store, args.root)
    _, manifest, report = verify_u4_evidence_root(args.root, store, repo=args.repo)
    print(
        f"verified U4 {manifest.qualification_state}: {report.selected_passed} selected, "
        f"{report.heldout_passed} heldout, {report.synthetic_refusals_passed} synthetic refusals"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
