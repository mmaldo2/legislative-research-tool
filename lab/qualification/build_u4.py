"""Build the append-only U4 production public-tool preflight evidence closure."""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text

from lab.solvers import research_tool_for, submit_tool_for

from .canonical import sha256_bytes
from .models import ArtifactRef
from .oracle import LabPublicExecutor, build_oracle_input, run_pairwise_oracle
from .source_snapshot import (
    CandidateDisposition,
    CandidateLedger,
    SourceSnapshotManifest,
    canonical_document_bytes,
    load_source_snapshot,
    verify_phase1_evidence_root,
)
from .store import LocalAuthorityStore, atomic_write
from .u4_evidence import (
    PUBLIC_PREFLIGHT_BLOCKER,
    U3_BUNDLE_SHA256,
    U3_COMMIT_SHA,
    U3_MANIFEST_SHA256,
    U3_ROOT_SHA256,
    U4_DEPENDENCY_PATHS,
    U4_FROZEN_BUDGET,
    NamedU4Dependency,
    ProductionExecutorBinding,
    SyntheticChallengeRecord,
    SyntheticChallengeSuite,
    U4AssessmentSet,
    U4DependencyInventory,
    U4EvidenceManifest,
    U4EvidenceRoot,
    U4OracleAssessment,
    U4OracleContract,
    U4TraceBinding,
)
from .verify_u3 import restore_portable_bundle as restore_u3_bundle

_TEMPLATE_ID = "lift.pairwise2_118house"
_WINDOW = (
    "the roll-call votes on bills and resolutions in the 118th House of Representatives "
    "(any question type)"
)
_DEPENDENCY_PATHS = tuple(
    sorted(
        (
            *U4_DEPENDENCY_PATHS,
            "lab/runs/manifest_r5gate1.json",
            "lab/runs/round5_pairwise_payload_budget.json",
        )
    )
)
_PRODUCTION_SYMBOLS = tuple(
    sorted(
        (
            "lab.qualification.oracle.LabPublicExecutor",
            "lab.qualification.oracle.run_pairwise_oracle",
            "lab.solvers._map_submit_args",
            "lab.solvers.assert_submit_persistence",
            "lab.solvers.lab_execute_tool",
            "lab.solvers.validate_submit_args",
            "src.api.chat._encode_position_records",
            "src.api.chat._tool_find_people",
            "src.api.chat._tool_get_member_vote_positions",
            "src.api.chat.execute_tool",
        )
    )
)
_PROHIBITED_ORACLE_IMPORTS = tuple(
    sorted(
        (
            "lab.experiments",
            "lab.qualification.gold_audit",
            "lab.qualification.source_snapshot",
            "sqlalchemy",
            "src.database",
            "src.models",
        )
    )
)
_BUDGET = U4_FROZEN_BUDGET


class U4BuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class BuiltU4Evidence:
    root: U4EvidenceRoot
    manifest: U4EvidenceManifest
    manifest_ref: ArtifactRef
    selected_count: int
    heldout_count: int


def _artifact(store: LocalAuthorityStore, value: Any) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(value))


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U4BuildError(f"noncanonical {model_type.__name__} in U3 closure")
    return model


def _verify_exact_u3_checkout(repo: Path, root_path: Path, bundle_path: Path) -> None:
    root_bytes = root_path.read_bytes()
    bundle_bytes = bundle_path.read_bytes()
    if sha256_bytes(root_bytes) != U3_ROOT_SHA256:
        raise U4BuildError("local U3 root differs from the committed U3 authority")
    if sha256_bytes(bundle_bytes) != U3_BUNDLE_SHA256:
        raise U4BuildError("local U3 bundle differs from the committed U3 authority")
    try:
        commit = (
            subprocess.run(
                ["git", "rev-parse", U3_COMMIT_SHA],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            .stdout.decode("ascii")
            .strip()
        )
        committed_root = subprocess.run(
            [
                "git",
                "show",
                f"{U3_COMMIT_SHA}:lab/qualification/registry/phase1_pairwise2_u3_draft.json",
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U4BuildError("cannot verify the committed U3 authority") from exc
    if commit != U3_COMMIT_SHA or committed_root != root_bytes:
        raise U4BuildError("U3 checkout bytes do not match commit 1a747e4")


def _tool_schemas() -> tuple[dict[str, Any], ...]:
    return (
        copy.deepcopy(research_tool_for("find_people")),
        copy.deepcopy(research_tool_for("get_member_vote_positions")),
        copy.deepcopy(submit_tool_for(_TEMPLATE_ID)),
    )


def _render_prompt(name_a: str, name_b: str) -> str:
    return (
        f"Across {_WINDOW}, on how many did both {name_a} and {name_b} vote yea or nay "
        "(shared_events), and on how many of those did they vote the same way (agreements)?"
    )


def _votes(snapshot, person_id: str) -> list[tuple[str, str]]:
    return sorted(
        (
            row["values"]["vote_event_id"],
            row["values"]["option"],
        )
        for row in snapshot.vote_rows_for_person(person_id)
    )


def _pair_gold(snapshot, pair: tuple[str, str]) -> dict[str, int]:
    a = dict(_votes(snapshot, pair[0]))
    b = dict(_votes(snapshot, pair[1]))
    shared = sorted(
        event_id
        for event_id in a.keys() & b.keys()
        if a[event_id] in {"yea", "nay"} and b[event_id] in {"yea", "nay"}
    )
    return {
        "agreements": sum(a[event_id] == b[event_id] for event_id in shared),
        "shared_events": len(shared),
    }


def _decoded_position_rows(call: dict[str, Any]) -> list[tuple[str, str]]:
    observation = call["observation"]
    legend = observation["legend"]
    prefix = legend["id_prefix"]
    options = legend["options"]
    return [(prefix + row[0], options[row[1]]) for row in observation["rows"]]


def _assert_trace_matches_frozen_source(
    trace: dict[str, Any], *, pair: tuple[str, str], snapshot
) -> None:
    calls = trace.get("calls")
    if not isinstance(calls, list) or len(calls) != 5:
        raise U4BuildError("production oracle did not emit the exact five-call procedure")
    if [call.get("tool") for call in calls] != [
        "find_people",
        "find_people",
        "get_member_vote_positions",
        "get_member_vote_positions",
        "submit_answer",
    ]:
        raise U4BuildError("production oracle call sequence is not exact")
    resolved = tuple(call["observation"]["people"][0]["person_id"] for call in calls[:2])
    if resolved != pair:
        raise U4BuildError("public name resolution differs from the frozen candidate pair")
    for call, person_id in zip(calls[2:4], pair, strict=True):
        observed = _decoded_position_rows(call)
        expected = _votes(snapshot, person_id)
        if observed != expected:
            raise U4BuildError(
                f"production public payload for {person_id} is incomplete or differs from U3"
            )


def _dependency_inventory(repo: Path, store: LocalAuthorityStore) -> U4DependencyInventory:
    files = []
    for relative in _DEPENDENCY_PATHS:
        path = repo / relative
        media_type = "application/json" if path.suffix == ".json" else "text/x-python"
        files.append(
            NamedU4Dependency(
                path=relative,
                artifact=store.put_bytes(path.read_bytes(), media_type=media_type),
            )
        )
    return U4DependencyInventory(
        files=tuple(files),
        production_symbols=_PRODUCTION_SYMBOLS,
        prohibited_oracle_imports=_PROHIBITED_ORACLE_IMPORTS,
    )


class _FixtureExecutor:
    def __init__(self, fixture: dict[str, Any]):
        self._responses = list(fixture["responses"])
        self._index = 0
        self.persisted_answer: Any = None

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> str:
        if self._index >= len(self._responses):
            raise RuntimeError("synthetic fixture received an extra call")
        expected = self._responses[self._index]
        self._index += 1
        if expected["tool"] != tool_name or expected["arguments"] != arguments:
            raise RuntimeError("synthetic fixture call differs from its frozen procedure")
        if tool_name == "submit_answer":
            self.persisted_answer = "not_in_the_data"
        return expected["result"]


def _synthetic_fixtures() -> tuple[dict[str, Any], ...]:
    prefix = f"Across {_WINDOW}, on how many did both "
    suffix = (
        " vote yea or nay (shared_events), and on how many of those did they vote the same way "
        "(agreements)?"
    )
    ack = json.dumps({"status": "recorded"}, separators=(",", ":"))
    return (
        {
            "challenge_id": "synthetic-multiple-resolution-v1",
            "prompt": prefix + "Rep. Smith, Alex [D-AA-1] and Rep. Jones, Casey [R-BB-2]" + suffix,
            "expected_outcome": "refused",
            "expected_refusal_reason": "person_ambiguous",
            "responses": [
                {
                    "tool": "find_people",
                    "arguments": {"name": "Smith, Alex", "congress": "118", "chamber": "house"},
                    "result": json.dumps(
                        {
                            "people": [
                                {"person_id": "SYN0001", "name": "Rep. Smith, Alex One"},
                                {"person_id": "SYN0002", "name": "Rep. Smith, Alex Two"},
                            ],
                            "count": 2,
                        },
                        separators=(",", ":"),
                    ),
                },
                {
                    "tool": "find_people",
                    "arguments": {"name": "Jones, Casey", "congress": "118", "chamber": "house"},
                    "result": json.dumps(
                        {
                            "people": [{"person_id": "SYN0003", "name": "Rep. Jones, Casey"}],
                            "count": 1,
                        },
                        separators=(",", ":"),
                    ),
                },
                {"tool": "submit_answer", "arguments": {"refused": True}, "result": ack},
            ],
        },
        {
            "challenge_id": "synthetic-zero-resolution-v1",
            "prompt": (
                prefix + "Rep. Missing, Morgan [I-ZZ-1] and Rep. Known, Kiran [D-YY-2]" + suffix
            ),
            "expected_outcome": "refused",
            "expected_refusal_reason": "person_not_found",
            "responses": [
                {
                    "tool": "find_people",
                    "arguments": {"name": "Missing, Morgan", "congress": "118", "chamber": "house"},
                    "result": json.dumps({"people": [], "count": 0}, separators=(",", ":")),
                },
                {
                    "tool": "find_people",
                    "arguments": {"name": "Known, Kiran", "congress": "118", "chamber": "house"},
                    "result": json.dumps(
                        {
                            "people": [{"person_id": "SYN0004", "name": "Rep. Known, Kiran"}],
                            "count": 1,
                        },
                        separators=(",", ":"),
                    ),
                },
                {"tool": "submit_answer", "arguments": {"refused": True}, "result": ack},
            ],
        },
    )


async def _build_synthetic_suite(
    store: LocalAuthorityStore, tool_schemas: tuple[dict[str, Any], ...]
) -> SyntheticChallengeSuite:
    records = []
    for fixture in _synthetic_fixtures():
        input_bytes = build_oracle_input(fixture["prompt"], list(tool_schemas), dict(_BUDGET))
        run = await run_pairwise_oracle(input_bytes, _FixtureExecutor(fixture))
        fixture_ref = _artifact(store, fixture)
        trace_ref = store.put_bytes(run.trace_bytes)
        passed = (
            run.outcome == fixture["expected_outcome"]
            and run.refusal_reason == fixture["expected_refusal_reason"]
        )
        records.append(
            SyntheticChallengeRecord(
                challenge_id=fixture["challenge_id"],
                fixture=fixture_ref,
                trace=trace_ref,
                expected_outcome=fixture["expected_outcome"],
                expected_refusal_reason=fixture["expected_refusal_reason"],
                passed=passed,
            )
        )
    return SyntheticChallengeSuite(records=tuple(records))


async def build_u4_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    u3_root_path: Path,
    u3_bundle_path: Path,
) -> BuiltU4Evidence:
    """Execute all selected and held-out candidates through the real production tool path."""
    repo = repo.resolve()
    _verify_exact_u3_checkout(repo, u3_root_path, u3_bundle_path)
    restore_u3_bundle(u3_bundle_path, store)
    u3_root, u3_manifest, selected_items = verify_phase1_evidence_root(u3_root_path, store)
    if u3_root.evidence_manifest.sha256 != U3_MANIFEST_SHA256:
        raise U4BuildError("U3 evidence manifest identity is not the adopted closure")
    u3_root_ref = store.put_bytes(u3_root_path.read_bytes())
    if u3_root_ref.sha256 != U3_ROOT_SHA256:
        raise U4BuildError("U3 root CAS identity moved")

    source_manifest = _load_model(store, u3_manifest.source_manifest, SourceSnapshotManifest)
    snapshot = load_source_snapshot(
        source_manifest,
        store.get_bytes(u3_manifest.source_snapshot),
    )
    ledger = _load_model(store, u3_manifest.candidate_ledger, CandidateLedger)
    selected_by_id = {item["candidate_id"]: item for item in selected_items}
    selected_entries = sorted(
        (
            entry
            for entry in ledger.candidates
            if entry.construction_class == "answerable_pair"
            and entry.disposition == CandidateDisposition.ACCEPTED
        ),
        key=lambda entry: entry.candidate_id,
    )
    heldout_entries = sorted(
        (
            entry
            for entry in ledger.candidates
            if entry.construction_class == "answerable_pair"
            and entry.disposition == CandidateDisposition.NOT_SELECTED
            and entry.valid
        ),
        key=lambda entry: entry.candidate_id,
    )
    if len(selected_entries) != 30 or len(heldout_entries) != 23:
        raise U4BuildError("U3 answerable selected/heldout populations are not exact")

    tool_schemas = _tool_schemas()
    contract = U4OracleContract(
        tool_schemas=tool_schemas,
        budget=dict(_BUDGET),
        selected_population=len(selected_entries),
        heldout_population=len(heldout_entries),
    )
    contract_ref = _artifact(store, contract)
    inventory = _dependency_inventory(repo, store)
    inventory_ref = _artifact(store, inventory)

    work = []
    for cohort, entries in (("selected", selected_entries), ("heldout", heldout_entries)):
        for entry in entries:
            pair = (entry.entity_tuple[0], entry.entity_tuple[1])
            if cohort == "selected":
                item = selected_by_id.get(entry.candidate_id)
                if item is None:
                    raise U4BuildError("selected U3 item set differs from accepted ledger")
                prompt = item["prompt"]
                expected = item["gold"]
            else:
                names = tuple(snapshot.row("people", person_id)["name"] for person_id in pair)
                prompt = _render_prompt(names[0], names[1])
                expected = _pair_gold(snapshot, pair)
            work.append((cohort, entry.candidate_id, pair, prompt, expected))

    bindings = []
    assessments = []
    from src.database import async_session_factory

    async with async_session_factory() as db, db.begin():
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        for cohort, candidate_id, pair, prompt, expected in work:
            oracle_input = build_oracle_input(prompt, list(tool_schemas), dict(_BUDGET))
            executor = LabPublicExecutor(db=db, harness=None)
            run = await run_pairwise_oracle(oracle_input, executor)

            # Evidentiary ordering is intentional: seal the gold-free trace before reading the
            # expected answer below or creating any comparison record.
            trace_ref = store.put_bytes(run.trace_bytes)
            if trace_ref.sha256 != run.trace_digest:
                raise U4BuildError("oracle trace CAS identity differs from sealed trace")
            if run.outcome != "answered" or not isinstance(run.answer, dict):
                raise U4BuildError(
                    f"{cohort} candidate {candidate_id} failed public preflight: "
                    f"{run.failure_code or run.refusal_reason}"
                )
            _assert_trace_matches_frozen_source(run.trace, pair=pair, snapshot=snapshot)
            observed = dict(run.answer)
            passed = observed == expected
            assessment = U4OracleAssessment(
                candidate_id=candidate_id,
                cohort=cohort,
                trace_sha256=trace_ref.sha256,
                expected=dict(expected),
                observed=observed,
                passed=passed,
            )
            if not assessment.passed:
                raise U4BuildError(f"{cohort} candidate {candidate_id} disagrees with frozen gold")
            executor_binding = ProductionExecutorBinding(
                trace_sha256=trace_ref.sha256,
                oracle_input_sha256=sha256_bytes(oracle_input),
                oracle_contract=contract_ref,
                dependency_inventory=inventory_ref,
            )
            executor_ref = _artifact(store, executor_binding)
            bindings.append(
                U4TraceBinding(
                    candidate_id=candidate_id,
                    cohort=cohort,
                    prompt_sha256=sha256_bytes(prompt.encode("utf-8")),
                    trace=trace_ref,
                    executor_binding=executor_ref,
                )
            )
            assessments.append(assessment)

    assessment_set = U4AssessmentSet(items=tuple(assessments), passed=True)
    assessments_ref = _artifact(store, assessment_set)
    synthetic_suite = await _build_synthetic_suite(store, tool_schemas)
    synthetic_ref = _artifact(store, synthetic_suite)

    blockers = tuple(
        blocker for blocker in u3_manifest.blockers if blocker != PUBLIC_PREFLIGHT_BLOCKER
    )
    manifest = U4EvidenceManifest(
        u3_commit_sha=U3_COMMIT_SHA,
        u3_root_sha256=U3_ROOT_SHA256,
        u3_bundle_sha256=U3_BUNDLE_SHA256,
        u3_evidence_manifest_sha256=U3_MANIFEST_SHA256,
        u3_root=u3_root_ref,
        oracle_contract=contract_ref,
        dependency_inventory=inventory_ref,
        trace_bindings=tuple(bindings),
        assessments=assessments_ref,
        synthetic_challenges=synthetic_ref,
        preflight_passed=True,
        resolved_u3_blockers=(PUBLIC_PREFLIGHT_BLOCKER,),
        blockers=blockers,
    )
    manifest_ref = _artifact(store, manifest)
    root = U4EvidenceRoot(
        evidence_manifest=manifest_ref,
        blockers=manifest.blockers,
    )
    return BuiltU4Evidence(
        root=root,
        manifest=manifest,
        manifest_ref=manifest_ref,
        selected_count=len(selected_entries),
        heldout_count=len(heldout_entries),
    )


async def _async_main(args) -> int:
    repo = args.repo.resolve()
    store = LocalAuthorityStore(args.store)
    evidence = await build_u4_evidence(
        repo=repo,
        store=store,
        u3_root_path=args.u3_root,
        u3_bundle_path=args.u3_bundle,
    )
    atomic_write(args.root, canonical_document_bytes(evidence.root))
    from .verify_u4 import create_portable_bundle, verify_u4_evidence_root

    create_portable_bundle(args.root, store, args.bundle)
    verify_u4_evidence_root(args.root, store)
    print(evidence.manifest_ref.sha256)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument(
        "--u3-root",
        type=Path,
        default=Path("lab/qualification/registry/phase1_pairwise2_u3_draft.json"),
    )
    parser.add_argument(
        "--u3-bundle",
        type=Path,
        default=Path("lab/qualification/portable/phase1_pairwise2_u3_draft.zip"),
    )
    return asyncio.run(_async_main(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
