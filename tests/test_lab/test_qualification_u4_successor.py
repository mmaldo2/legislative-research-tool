"""Focused population, profile, and real-ambiguity tests for U4r1."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.build_u4 import _FixtureExecutor, _tool_schemas
from lab.qualification.models import ArtifactRef
from lab.qualification.oracle import _parse_prompt, build_oracle_input, run_pairwise_oracle
from lab.qualification.source_snapshot import (
    NamedArtifactRef,
    SourceSnapshotManifest,
    load_source_snapshot,
)
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u3_successor import (
    SuccessorCandidateLedger,
    U3SuccessorEvidenceManifest,
)
from lab.qualification.u4_evidence import (
    U4_FROZEN_BUDGET,
    U4_PRODUCTION_SYMBOLS,
    U4_PROHIBITED_ORACLE_IMPORTS,
)
from lab.qualification.u4_successor import (
    U4_SUCCESSOR_DEPENDENCY_PATHS,
    U4SuccessorDependencyInventory,
    U4SuccessorOracleContract,
    U4SuccessorProfile,
    build_u4_work_items,
    verify_u4_successor_dependencies,
)
from lab.qualification.verify_u3_successor import (
    restore_portable_bundle as restore_u3_bundle,
)
from lab.qualification.verify_u3_successor import (
    verify_u3_successor_evidence_root,
)
from lab.qualification.verify_u4_successor import (
    U4SuccessorVerificationError,
    _verify_ambiguity_trace,
)

REPO = Path(__file__).resolve().parents[2]
U3_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u3r1_draft.json"
U3_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip"


def _profile() -> U4SuccessorProfile:
    return U4SuccessorProfile(
        schema_version="phase1-pairwise2-u4-successor-profile/v1",
        task_id="lift.pairwise2_118house",
        implementation_commit_sha="a" * 40,
        u3_evidence_commit_sha="ab49110be85335523ac90bab554acf1da44ea966",
        u3_root_path="lab/qualification/registry/phase1_pairwise2_u3r1_draft.json",
        u3_bundle_path="lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip",
        u3_root_sha256="e247ef74697a9f3bcb9d418b524ec354cb67cd1c4db36bbfe6381c8d1e48097e",
        u3_bundle_sha256="211c083453ee0936f69f4f82ee8bd9ea7112f3c4a3e1720a365542da81e1dfbb",
        u3_manifest_sha256="12e8bdc02e01d7318c6945151f8e53c36f93102a14a086d015fd49d7fc628890",
        selected_answerable_population=30,
        heldout_answerable_population=23,
        selected_ambiguity_population=7,
        resolved_u3_blocker="production_public_tool_preflight_missing",
        retained_blockers=(
            "external_adapter_lineage_completeness_unverified",
            "independent_reviewer_approvals_missing",
        ),
        execution_mode="qualification_only",
        analysis_only=True,
        claim_eligible=False,
    )


@pytest.fixture(scope="module")
def work_items(tmp_path_factory):
    store = LocalAuthorityStore(tmp_path_factory.mktemp("u4-successor-u3"))
    restore_u3_bundle(U3_BUNDLE, store)
    _, manifest, selected = verify_u3_successor_evidence_root(U3_ROOT, store, repo=REPO)
    assert isinstance(manifest, U3SuccessorEvidenceManifest)
    source_manifest = SourceSnapshotManifest.model_validate_json(
        store.get_bytes(manifest.source_manifest)
    )
    snapshot = load_source_snapshot(source_manifest, store.get_bytes(manifest.source_snapshot))
    ledger = SuccessorCandidateLedger.model_validate_json(
        store.get_bytes(manifest.candidate_ledger)
    )
    return build_u4_work_items(snapshot, ledger, selected, _profile())


def test_u4_successor_population_is_exact_and_includes_real_twins(work_items):
    counts = {
        cohort: sum(item.cohort == cohort for item in work_items)
        for cohort in (
            "selected_answerable",
            "heldout_answerable",
            "selected_ambiguity",
        )
    }
    assert counts == {
        "selected_answerable": 30,
        "heldout_answerable": 23,
        "selected_ambiguity": 7,
    }
    for item in work_items:
        if item.cohort == "selected_ambiguity":
            assert item.expected_refusal_reason == "person_ambiguous"
            assert all(len(group) >= 2 for group in item.resolved_members)
            _parse_prompt(item.prompt)


def test_u4_profile_and_dependency_policy_fail_closed():
    profile = _profile()
    with pytest.raises(ValidationError, match="retained blockers"):
        U4SuccessorProfile.model_validate(
            {**profile.model_dump(mode="json"), "retained_blockers": ()}
        )
    with pytest.raises(ValidationError, match="prohibited-import policy"):
        U4SuccessorDependencyInventory(
            schema_version="phase1-pairwise2-u4-successor-dependencies/v1",
            implementation_commit_sha="a" * 40,
            files=tuple(
                NamedArtifactRef(
                    name=path,
                    artifact=ArtifactRef(
                        uri=f"cas://sha256/{'b' * 64}",
                        sha256="b" * 64,
                        size_bytes=1,
                    ),
                )
                for path in U4_SUCCESSOR_DEPENDENCY_PATHS
            ),
            production_symbols=U4_PRODUCTION_SYMBOLS,
            prohibited_oracle_imports=(),
        )
    assert U4_PROHIBITED_ORACLE_IMPORTS and U4_PRODUCTION_SYMBOLS


def test_runtime_dependency_checkout_mutation_is_killed(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    store = LocalAuthorityStore(tmp_path / "store")
    pinned = b"pinned implementation bytes\n"
    refs = []
    for path in U4_SUCCESSOR_DEPENDENCY_PATHS:
        destination = repo / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(pinned)
        refs.append(
            NamedArtifactRef(
                name=path,
                artifact=store.put_bytes(pinned, media_type="text/x-python"),
            )
        )
    inventory = U4SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u4-successor-dependencies/v1",
        implementation_commit_sha="a" * 40,
        files=tuple(refs),
        production_symbols=U4_PRODUCTION_SYMBOLS,
        prohibited_oracle_imports=U4_PROHIBITED_ORACLE_IMPORTS,
    )
    monkeypatch.setattr(
        "lab.qualification.u4_successor._git_show",
        lambda _repo, _commit, _path: pinned,
    )
    (repo / U4_SUCCESSOR_DEPENDENCY_PATHS[0]).write_bytes(b"fail-open mutation\n")
    with pytest.raises(ValueError, match="runtime dependency"):
        verify_u4_successor_dependencies(inventory, store, repo)


@pytest.mark.asyncio
async def test_real_ambiguity_trace_replays_and_match_set_mutation_is_killed(work_items):
    item = next(item for item in work_items if item.cohort == "selected_ambiguity")
    query_a, query_b, congress, chamber = _parse_prompt(item.prompt)
    responses = []
    for query, people in zip((query_a, query_b), item.resolved_members, strict=True):
        responses.append(
            {
                "tool": "find_people",
                "arguments": {"name": query, "congress": congress, "chamber": chamber},
                "result": json.dumps(
                    {
                        "people": [
                            {"person_id": person_id, "name": f"Rep. {person_id}"}
                            for person_id in people
                        ],
                        "count": len(people),
                    },
                    separators=(",", ":"),
                ),
            }
        )
    responses.append(
        {
            "tool": "submit_answer",
            "arguments": {"refused": True},
            "result": json.dumps({"status": "recorded"}, separators=(",", ":")),
        }
    )
    executor = _FixtureExecutor({"responses": responses})
    contract = U4SuccessorOracleContract(
        schema_version="phase1-pairwise2-u4-successor-oracle-contract/v1",
        tool_schemas=_tool_schemas(),
        budget=dict(U4_FROZEN_BUDGET),
        selected_answerable_population=30,
        heldout_answerable_population=23,
        selected_ambiguity_population=7,
    )
    oracle_input = build_oracle_input(
        item.prompt, list(contract.tool_schemas), dict(contract.budget)
    )
    run = await run_pairwise_oracle(oracle_input, executor)
    assert run.outcome == "refused" and run.refusal_reason == "person_ambiguous"
    assert (
        _verify_ambiguity_trace(
            run.trace_bytes,
            prompt=item.prompt,
            resolved_members=item.resolved_members,
            contract=contract,
        )
        == oracle_input
    )
    mutated = (("X000000",), item.resolved_members[1])
    with pytest.raises(U4SuccessorVerificationError, match="genuine multi-match|match sets"):
        _verify_ambiguity_trace(
            run.trace_bytes,
            prompt=item.prompt,
            resolved_members=mutated,
            contract=contract,
        )
