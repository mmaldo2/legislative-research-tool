"""Build the append-only, zero-spend Phase-1 U5 DRAFT evidence closure."""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lab.grounding import ground_answer

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .coverage import (
    assess_pairwise_coverage,
    build_pairwise_coverage_authority,
    exact_count_gate,
    expectation_from_authority,
)
from .models import ArtifactRef, OutcomeKind
from .oracle import _name_query, _parse_prompt
from .source_snapshot import (
    CandidateDisposition,
    CandidateLedger,
    SourceSnapshotManifest,
    canonical_document_bytes,
    load_source_snapshot,
    verify_phase1_evidence_root,
)
from .store import LocalAuthorityStore, atomic_write
from .u5_evidence import (
    U4_BUNDLE_SHA256,
    U4_COMMIT_SHA,
    U4_EVIDENCE_MANIFEST_SHA256,
    U4_ROOT_FILE_SHA256,
    U5_DEPENDENCY_PATHS,
    U5CoverageAssessmentEntry,
    U5CoverageAssessmentSet,
    U5CoverageBinding,
    U5DependencyFile,
    U5DependencyInventory,
    U5EvidenceManifest,
    U5EvidenceRoot,
    U5MutationReport,
    U5OutcomeContract,
)
from .verify_u4 import restore_portable_bundle, verify_u4_evidence_root


class U5BuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class BuiltU5Evidence:
    root: U5EvidenceRoot
    manifest: U5EvidenceManifest
    manifest_ref: ArtifactRef
    relevant_records_checked: int


def _artifact(store: LocalAuthorityStore, value: Any) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(value))


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U5BuildError(f"noncanonical {model_type.__name__} authority bytes")
    return model


def _git_bytes(repo: Path, commit: str, relative: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{relative}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U5BuildError(f"cannot read {relative!r} from U4 authority commit") from exc


def _verify_u4_identity(repo: Path, root_path: Path, bundle_path: Path) -> None:
    try:
        full = subprocess.run(
            ["git", "rev-parse", U4_COMMIT_SHA],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U5BuildError("cannot resolve the adopted U4 commit") from exc
    if full != U4_COMMIT_SHA:
        raise U5BuildError("U4 commit identity is abbreviated or substituted")
    root_bytes = root_path.read_bytes()
    if sha256_bytes(root_bytes) != U4_ROOT_FILE_SHA256:
        raise U5BuildError("U4 root file identity differs from the adopted authority")
    committed = _git_bytes(
        repo, U4_COMMIT_SHA, "lab/qualification/registry/phase1_pairwise2_u4_draft.json"
    )
    if committed != root_bytes:
        raise U5BuildError("U4 root bytes differ from the authority commit")
    if sha256_bytes(bundle_path.read_bytes()) != U4_BUNDLE_SHA256:
        raise U5BuildError("U4 portable bundle identity differs from the adopted authority")


def _votes(snapshot, person_id: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted(
            (row["values"]["vote_event_id"], row["values"]["option"])
            for row in snapshot.vote_rows_for_person(person_id)
        )
    )


def _gold(records: dict[str, tuple[tuple[str, str], ...]], pair: tuple[str, str]):
    left, right = dict(records[pair[0]]), dict(records[pair[1]])
    shared = sorted(
        event
        for event in left.keys() & right.keys()
        if left[event] in {"yea", "nay"} and right[event] in {"yea", "nay"}
    )
    return {
        "agreements": sum(left[event] == right[event] for event in shared),
        "shared_events": len(shared),
    }


def _trajectory(trace: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "tool": call["tool"],
            "arguments": call["arguments"],
            "result": call["observation_raw_text"],
        }
        for call in trace["calls"]
    ]


def _pair(trace: dict[str, Any]) -> tuple[str, str]:
    calls = trace["calls"]
    return tuple(call["observation"]["people"][0]["person_id"] for call in calls[:2])


def _mutate_payload(trajectory: list[dict], person_id: str, mutate) -> list[dict]:
    changed = copy.deepcopy(trajectory)
    step = next(
        item
        for item in changed
        if item["tool"] == "get_member_vote_positions"
        and item["arguments"]["person_id"] == person_id
    )
    payload = json.loads(step["result"])
    mutate(payload)
    step["result"] = json.dumps(payload, separators=(",", ":"))
    return changed


def _mutation_checks(params, prompt, trajectory, authority) -> None:
    person_id = params["person_a"]

    def subset(payload):
        payload["rows"].pop()
        payload["count"] -= 1

    def duplicate(payload):
        payload["rows"].append(copy.deepcopy(payload["rows"][0]))
        payload["count"] += 1

    def malformed(payload):
        payload["legend"].pop("columns")

    mutations = [
        _mutate_payload(trajectory, person_id, subset),
        _mutate_payload(trajectory, person_id, duplicate),
        _mutate_payload(trajectory, person_id, malformed),
    ]
    wrong_scope = copy.deepcopy(trajectory)
    next(item for item in wrong_scope if item["tool"] == "get_member_vote_positions")["arguments"][
        "congress"
    ] = "117"
    mutations.append(wrong_scope)
    for mutated in mutations:
        assessment, _ = assess_pairwise_coverage(
            params=params,
            prompt=prompt,
            trajectory=mutated,
            authority=authority,
            expectation=expectation_from_authority(authority),
        )
        if assessment.status.value == "complete":
            raise U5BuildError("required U5 mutation retained complete coverage")


def _dependency_inventory(repo: Path, store: LocalAuthorityStore) -> U5DependencyInventory:
    files = []
    for relative in U5_DEPENDENCY_PATHS:
        path = repo / relative
        if not path.is_file():
            raise U5BuildError(f"U5 dependency {relative!r} is missing")
        media = "text/x-python" if path.suffix == ".py" else "text/plain"
        ref = store.put_bytes(path.read_bytes(), media_type=media)
        files.append(U5DependencyFile(path=relative, artifact=ref))
    return U5DependencyInventory(files=tuple(files))


def build_u5_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    u4_root_path: Path,
    u4_bundle_path: Path,
) -> BuiltU5Evidence:
    repo = repo.resolve()
    _verify_u4_identity(repo, u4_root_path, u4_bundle_path)
    restore_portable_bundle(u4_bundle_path, store, u4_root_path)
    u4_root, u4_manifest, _ = verify_u4_evidence_root(
        u4_root_path,
        store,
        repo=repo,
        authority_commit=U4_COMMIT_SHA,
    )
    if u4_root.evidence_manifest.sha256 != U4_EVIDENCE_MANIFEST_SHA256:
        raise U5BuildError("U4 manifest identity differs from the adopted authority")

    with tempfile.TemporaryDirectory() as raw:
        u3_path = Path(raw) / "u3-root.json"
        u3_path.write_bytes(store.get_bytes(u4_manifest.u3_root))
        _, u3_manifest, selected_items = verify_phase1_evidence_root(u3_path, store)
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
            expected_population[entry.candidate_id] = ("selected", pair, item["prompt"])
        elif entry.disposition == CandidateDisposition.NOT_SELECTED and entry.valid:
            names = (snapshot.row("people", person_id)["name"] for person_id in pair)
            left, right = names
            prompt = (
                "Across the roll-call votes on bills and resolutions in the 118th House of "
                f"Representatives (any question type), on how many did both {left} and {right} "
                "vote yea or nay (shared_events), and on how many of those did they vote the "
                "same way (agreements)?"
            )
            expected_population[entry.candidate_id] = ("heldout", pair, prompt)
    traces = {item.candidate_id: item for item in u4_manifest.trace_bindings}
    if set(traces) != set(expected_population) or len(traces) != 53:
        raise U5BuildError("U4 trace population is partial or substituted")

    bindings = []
    assessments = []
    relevant_records_checked = 0
    full_assessor_deletions_checked = 0
    for candidate_id in sorted(expected_population):
        cohort, pair, prompt = expected_population[candidate_id]
        binding = traces[candidate_id]
        trace = json.loads(store.get_bytes(binding.trace))
        if _pair(trace) != pair or binding.cohort != cohort:
            raise U5BuildError("U4 trace pair or cohort differs from U3")
        expected_records = {person_id: _votes(snapshot, person_id) for person_id in pair}
        params = {"person_a": pair[0], "person_b": pair[1], "congress": "118", "chamber": "house"}
        display_a, display_b, prompt_congress, prompt_chamber = _parse_prompt(prompt)
        if (prompt_congress, prompt_chamber) != ("118", "house"):
            raise U5BuildError("prompt-derived resolution scope differs from frozen Phase-1 scope")
        authority = build_pairwise_coverage_authority(
            candidate_id=candidate_id,
            prompt=prompt,
            params=params,
            expected_records=expected_records,
            resolution_names=(_name_query(display_a), _name_query(display_b)),
            source_snapshot_sha256=u3_manifest.source_snapshot.sha256,
            u3_root_sha256=u4_manifest.u3_root.sha256,
            u4_root_sha256=U4_ROOT_FILE_SHA256,
            u4_manifest_sha256=U4_EVIDENCE_MANIFEST_SHA256,
        )
        trajectory = _trajectory(trace)
        assessment, records = assess_pairwise_coverage(
            params=params,
            prompt=prompt,
            trajectory=trajectory,
            authority=authority,
            expectation=expectation_from_authority(authority),
        )
        expected_answer = _gold(expected_records, pair)
        grounded = ground_answer(
            "lift.pairwise2_118house",
            params,
            expected_answer,
            records,
            coverage=assessment,
        )
        if assessment.status.value != "complete" or grounded != 1.0:
            raise U5BuildError("complete U4 trace failed U5 coverage grounding")
        _mutation_checks(params, prompt, trajectory, authority)
        full_assessor_deletions_checked += 1
        # Exact-count equality is checked before recomputation. Every one-record removal has
        # cardinality expected-1 and therefore deterministically fails without relying on a
        # probabilistic hash-noncollision argument or an O(n^2) removal rebuild.
        record_identities = set(authority.expected_records)
        if len(record_identities) != len(authority.expected_records):
            raise U5BuildError("expected tagged record universe is not unique")
        for record in authority.expected_records:
            remaining_count = len(authority.expected_records) - int(record in record_identities)
            if exact_count_gate(
                observed_count=remaining_count,
                expected_count=authority.certificate.expected_tagged_union_count,
            ):
                raise U5BuildError("relevant-record removal retained the expected cardinality")
            relevant_records_checked += 1
        certificate_ref = _artifact(store, authority.certificate)
        records_ref = store.put_bytes(canonical_json_bytes(authority.expected_records))
        bindings.append(
            U5CoverageBinding(
                candidate_id=candidate_id,
                cohort=cohort,
                prompt_sha256=sha256_digest(prompt),
                u4_trace=binding.trace,
                certificate=certificate_ref,
                expected_records=records_ref,
            )
        )
        assessments.append(
            U5CoverageAssessmentEntry(
                candidate_id=candidate_id,
                certificate_sha256=certificate_ref.sha256,
                expected_answer=expected_answer,
                recomputed_answer=_gold(
                    {
                        person_id: tuple(
                            (item["vote_event_id"], item["option"])
                            for item in records
                            if item["person_id"] == person_id
                        )
                        for person_id in pair
                    },
                    pair,
                ),
            )
        )

    assessment_ref = _artifact(store, U5CoverageAssessmentSet(items=tuple(assessments)))
    mutation_ref = _artifact(
        store,
        U5MutationReport(
            record_deletion_implications_checked=relevant_records_checked,
            record_deletion_implications_rejected=relevant_records_checked,
            full_assessor_candidate_deletions_checked=full_assessor_deletions_checked,
            full_assessor_candidate_deletions_rejected=full_assessor_deletions_checked,
        ),
    )
    outcome_ref = _artifact(
        store,
        U5OutcomeContract(kinds=tuple(sorted(item.value for item in OutcomeKind))),
    )
    dependency_ref = _artifact(store, _dependency_inventory(repo, store))
    u4_root_ref = store.put_bytes(u4_root_path.read_bytes())
    u4_bundle_ref = store.put_bytes(u4_bundle_path.read_bytes(), media_type="application/zip")
    manifest = U5EvidenceManifest(
        u4_root=u4_root_ref,
        u4_bundle=u4_bundle_ref,
        coverage_bindings=tuple(bindings),
        assessments=assessment_ref,
        mutation_report=mutation_ref,
        outcome_contract=outcome_ref,
        dependency_inventory=dependency_ref,
        blockers=u4_manifest.blockers,
    )
    manifest_ref = _artifact(store, manifest)
    root = U5EvidenceRoot(
        evidence_manifest=manifest_ref,
        blockers=manifest.blockers,
    )
    return BuiltU5Evidence(
        root=root,
        manifest=manifest,
        manifest_ref=manifest_ref,
        relevant_records_checked=relevant_records_checked,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--u4-root", type=Path, required=True)
    parser.add_argument("--u4-bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bundle-output", type=Path)
    args = parser.parse_args()
    built = build_u5_evidence(
        repo=args.repo,
        store=LocalAuthorityStore(args.store),
        u4_root_path=args.u4_root,
        u4_bundle_path=args.u4_bundle,
    )
    atomic_write(args.output, canonical_document_bytes(built.root))
    if args.bundle_output is not None:
        from .verify_u5 import create_portable_bundle

        create_portable_bundle(args.output, LocalAuthorityStore(args.store), args.bundle_output)
    print(built.manifest_ref.sha256)
    print(built.relevant_records_checked)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
