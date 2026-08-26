"""Focused determinism and fail-closed tests for the U7r2 freeze generator."""

from __future__ import annotations

import json
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path

import pytest

from lab.qualification.build_round6_u7r2_spec import (
    AuthenticatedFreezeLineage,
    Round6FreezeError,
    SmokeSourceAuthority,
    _assemble_round6_u7r2_freeze,
    _atomic_create,
    authenticate_freeze_lineage,
    build_and_write_round6_u7r2_freeze,
    build_round6_u7r2_freeze,
)
from lab.qualification.build_u7_experiment_profile import (
    assemble_u7_experiment_profile,
)
from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    ROUND6_HARNESS_APPARATUS_PATHS,
    IdentityPin,
    RuntimeDependencyContract,
    RuntimeDependencyPin,
)
from lab.qualification.models import ArtifactRef
from lab.qualification.semantic_canary import (
    SEMANTIC_CANARY_ARTIFACT_PATH,
    SEMANTIC_CANARY_ARTIFACT_SHA256,
    SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
)
from lab.qualification.u7_experiment_contract import (
    U6_BLOCKERS,
    U6_BUNDLE_PATH,
    U6_BUNDLE_SHA256,
    U6_BUNDLE_SIZE_BYTES,
    U6_EVIDENCE_COMMIT_SHA,
    U6_IMPLEMENTATION_COMMIT_SHA,
    U6_MANIFEST_SHA256,
    U6_MANIFEST_SIZE_BYTES,
    U6_ROOT_PATH,
    U6_ROOT_SHA256,
    U6_ROOT_SIZE_BYTES,
    U3PopulationAuthority,
    U6PredecessorDescriptor,
    U7ContractError,
    canonical_document_bytes,
)

IMPLEMENTATION_COMMIT = "1" * 40


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _artifact(marker: str, *, size: int = 1) -> ArtifactRef:
    return ArtifactRef(
        uri=f"cas://sha256/{marker * 64}",
        sha256=marker * 64,
        size_bytes=size,
    )


def _runtime() -> RuntimeDependencyContract:
    pins = tuple(
        RuntimeDependencyPin(
            path=path,
            sha256=sha256_bytes(path.encode()),
            size_bytes=len(path.encode()),
        )
        for path in ROUND6_HARNESS_APPARATUS_PATHS
    )
    return RuntimeDependencyContract(
        implementation_commit_sha=IMPLEMENTATION_COMMIT,
        implementation_tree_sha="2" * 40,
        dependencies=pins,
        dependency_set_sha256=sha256_digest(pins),
    )


def _prompt_inventory(answerable: tuple[str, ...], twins: tuple[str, ...]) -> bytes:
    rows = []
    for index, candidate_id in enumerate(answerable):
        rows.append(
            {
                "candidate_id": candidate_id,
                "gold": {"agreements": index, "shared_events": index + 1},
                "grader": "fields",
                "is_refusal": False,
                "params": {
                    "chamber": "house",
                    "congress": "118",
                    "person_a": f"A{index:02d}",
                    "person_b": f"B{index:02d}",
                },
                "prompt": f"answerable prompt {index}",
                "refusal_reason": None,
                "template_id": "lift.pairwise2_118house",
            }
        )
    for index, candidate_id in enumerate(twins):
        rows.append(
            {
                "candidate_id": candidate_id,
                "gold": "not_in_the_data",
                "grader": "refusal_correct",
                "is_refusal": True,
                "params": {
                    "chamber": "house",
                    "congress": "118",
                    "person_a": f"TA{index:02d}",
                    "person_b": f"TB{index:02d}",
                },
                "prompt": f"twin prompt {index}",
                "refusal_reason": "person_ambiguous",
                "template_id": "lift.pairwise2_118house",
            }
        )
    return canonical_document_bytes(rows)


def _lineage() -> AuthenticatedFreezeLineage:
    answerable = tuple(f"{index + 1:064x}" for index in range(30))
    twins = tuple(f"{index + 101:064x}" for index in range(7))
    holdouts = tuple(f"{index + 201:064x}" for index in range(23))
    prompts = _prompt_inventory(answerable, twins)
    ledger = _artifact("a", size=100)
    prompt_ref = ArtifactRef(
        uri=f"cas://sha256/{sha256_bytes(prompts)}",
        sha256=sha256_bytes(prompts),
        size_bytes=len(prompts),
    )
    snapshot = _artifact("c", size=200)
    population = U3PopulationAuthority(
        schema_version="phase1-pairwise2-u3-population-authority/v1",
        evidence_commit_sha="3" * 40,
        root_sha256="4" * 64,
        manifest_sha256="5" * 64,
        bundle_sha256="6" * 64,
        instance_inventory=ledger,
        prompt_inventory=prompt_ref,
        dataset_snapshot=snapshot,
        answerable_instance_ids=answerable,
        ambiguity_twin_instance_ids=twins,
        answerable_holdout_instance_ids=holdouts,
    )
    predecessor = U6PredecessorDescriptor(
        schema_version="phase1-pairwise2-u6-predecessor/v1",
        evidence_commit_sha=U6_EVIDENCE_COMMIT_SHA,
        implementation_commit_sha=U6_IMPLEMENTATION_COMMIT_SHA,
        root_path=U6_ROOT_PATH,
        root_sha256=U6_ROOT_SHA256,
        root_size_bytes=U6_ROOT_SIZE_BYTES,
        manifest_sha256=U6_MANIFEST_SHA256,
        manifest_size_bytes=U6_MANIFEST_SIZE_BYTES,
        bundle_path=U6_BUNDLE_PATH,
        bundle_sha256=U6_BUNDLE_SHA256,
        bundle_size_bytes=U6_BUNDLE_SIZE_BYTES,
        blockers=U6_BLOCKERS,
    )
    smoke_prompt = "authenticated zero-weight smoke prompt"
    smoke_source = SmokeSourceAuthority(
        candidate_id=holdouts[0],
        candidate_row_sha256="7" * 64,
        entity_tuple=("S001", "C001"),
        candidate_ledger=IdentityPin(
            path=ledger.uri, sha256=ledger.sha256, size_bytes=ledger.size_bytes
        ),
        source_snapshot=IdentityPin(
            path=snapshot.uri, sha256=snapshot.sha256, size_bytes=snapshot.size_bytes
        ),
        u5_prompt_sha256=sha256_bytes(smoke_prompt.encode()),
        u5_certificate=_artifact("d"),
        u5_expected_records=_artifact("e"),
    )
    return AuthenticatedFreezeLineage(
        predecessor=predecessor,
        population=population,
        prompt_inventory_payload=prompts,
        smoke_prompt=smoke_prompt,
        smoke_gold={"agreements": 2, "shared_events": 3},
        smoke_source=smoke_source,
        u5_evidence_commit_sha="8" * 40,
        u5_root=IdentityPin(
            path="lab/qualification/registry/phase1_pairwise2_u5r1_draft.json",
            sha256="9" * 64,
            size_bytes=1,
        ),
        u5_root_sha256="9" * 64,
        u5_manifest_sha256="a" * 64,
        u5_bundle=IdentityPin(
            path="lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip",
            sha256="b" * 64,
            size_bytes=1,
        ),
        u5_bundle_sha256="b" * 64,
    )


def _canary() -> IdentityPin:
    return IdentityPin(
        path=SEMANTIC_CANARY_ARTIFACT_PATH,
        sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
        size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    )


def test_two_builds_are_byte_identical_and_compile_exact_381_rows(repo_root: Path):
    first = _assemble_round6_u7r2_freeze(
        repo=repo_root,
        implementation_commit_sha=IMPLEMENTATION_COMMIT,
        runtime=_runtime(),
        lineage=_lineage(),
        canary=_canary(),
    )
    second = _assemble_round6_u7r2_freeze(
        repo=repo_root,
        implementation_commit_sha=IMPLEMENTATION_COMMIT,
        runtime=_runtime(),
        lineage=_lineage(),
        canary=_canary(),
    )

    assert first.spec_bytes == second.spec_bytes
    assert first.schedule_bytes == second.schedule_bytes
    assert first.smoke_prompt_bytes == second.smoke_prompt_bytes
    assert first.smoke_gold_bytes == second.smoke_gold_bytes
    assert first.profile_inputs_bytes == second.profile_inputs_bytes
    assert first.spec.stages.confirmatory_stage_rows == 381
    assert first.protocol.ambiguity_twin_cells == ("D",)
    assert first.spec.interleaving_cache.cache_enabled is False
    assert first.spec.interleaving_cache.provider_side_batching_permitted is False


def test_postfreeze_profile_projection_is_deterministic_and_remains_blocked(repo_root: Path):
    frozen = _assemble_round6_u7r2_freeze(
        repo=repo_root,
        implementation_commit_sha=IMPLEMENTATION_COMMIT,
        runtime=_runtime(),
        lineage=_lineage(),
        canary=_canary(),
    )
    prereg = b"# append-only U7r2 preregistration\n"
    profile = assemble_u7_experiment_profile(
        frozen.profile_inputs,
        spec_commit_sha="b" * 40,
        prereg_path="docs/plans/rev6.5-u7r2-prereg.md",
        prereg_commit_sha="b" * 40,
        prereg_payload=prereg,
    )

    assert profile.implementation_commit_sha == IMPLEMENTATION_COMMIT
    assert profile.spec_file_sha256 == sha256_bytes(frozen.spec_bytes)
    assert profile.prereg_file_sha256 == sha256_bytes(prereg)
    assert profile.blockers == (
        "external_adapter_lineage_completeness_unverified",
        "independent_reviewer_approvals_missing",
    )
    assert profile.round6_execution_authorized is False
    assert profile.claim_eligible is False
    assert profile == type(profile).model_validate_json(
        json.dumps(profile.model_dump(mode="json"), sort_keys=True)
    )


def test_profile_projection_rejects_noncanonical_preregistration_path(repo_root: Path):
    frozen = _assemble_round6_u7r2_freeze(
        repo=repo_root,
        implementation_commit_sha=IMPLEMENTATION_COMMIT,
        runtime=_runtime(),
        lineage=_lineage(),
        canary=_canary(),
    )
    with pytest.raises(U7ContractError, match="normalized and repository-relative"):
        assemble_u7_experiment_profile(
            frozen.profile_inputs,
            spec_commit_sha="b" * 40,
            prereg_path="docs/plans/../rewritten.md",
            prereg_commit_sha="b" * 40,
            prereg_payload=b"rewrite",
        )


def test_prompt_inventory_mutation_is_rejected(repo_root: Path):
    lineage = _lineage()
    mutated = replace(
        lineage,
        prompt_inventory_payload=lineage.prompt_inventory_payload + b" ",
    )

    with pytest.raises(Round6FreezeError, match="prompt inventory bytes"):
        _assemble_round6_u7r2_freeze(
            repo=repo_root,
            implementation_commit_sha=IMPLEMENTATION_COMMIT,
            runtime=_runtime(),
            lineage=mutated,
            canary=_canary(),
        )


def test_u5_smoke_prompt_identity_mutation_is_rejected(repo_root: Path):
    lineage = _lineage()
    mutated_source = lineage.smoke_source.model_copy(update={"u5_prompt_sha256": "f" * 64})

    with pytest.raises(Round6FreezeError, match="U5 prompt identity"):
        _assemble_round6_u7r2_freeze(
            repo=repo_root,
            implementation_commit_sha=IMPLEMENTATION_COMMIT,
            runtime=_runtime(),
            lineage=replace(lineage, smoke_source=mutated_source),
            canary=_canary(),
        )


def test_semantic_canary_self_asserted_pin_is_rejected(repo_root: Path):
    forged = _canary().model_copy(update={"sha256": "f" * 64})

    with pytest.raises(Round6FreezeError, match="semantic-canary authority"):
        _assemble_round6_u7r2_freeze(
            repo=repo_root,
            implementation_commit_sha=IMPLEMENTATION_COMMIT,
            runtime=_runtime(),
            lineage=_lineage(),
            canary=forged,
        )


def test_historical_lineage_and_smoke_are_recovered_from_exact_git_bytes(repo_root: Path):
    lineage = authenticate_freeze_lineage(repo_root)

    assert len(lineage.population.answerable_instance_ids) == 30
    assert len(lineage.population.ambiguity_twin_instance_ids) == 7
    assert len(lineage.population.answerable_holdout_instance_ids) == 23
    assert lineage.smoke_source.candidate_id == (
        "00d1655268b2a823a86984ec9518310970efdee91e55d39b487982c46b1a18f9"
    )
    assert lineage.smoke_source.entity_tuple == ("S001211", "C001087")
    assert lineage.smoke_gold == {"agreements": 442, "shared_events": 1175}
    assert sha256_bytes(lineage.smoke_prompt.encode("utf-8")) == (
        "0ab8fbd8b70750a176406439f09b845c46a2807666603e8723424efacf3103c5"
    )


def test_stale_implementation_commit_before_generator_is_rejected(repo_root: Path):
    stale = subprocess.run(
        ["git", "rev-parse", "d7ea34f"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    with pytest.raises(Round6FreezeError, match="predates the U7r2 freeze generator"):
        build_round6_u7r2_freeze(repo=repo_root, implementation_commit_sha=stale)


def _canonical_outputs(repo: Path) -> list[Path]:
    return [
        repo / "lab/qualification/specs/round6_pairwise2_u7r2_experiment.json",
        repo / "lab/qualification/specs/round6_pairwise2_u7r2_schedule.json",
        repo / "lab/qualification/specs/round6_pairwise2_u7r2_smoke_prompt.txt",
        repo / "lab/qualification/specs/round6_pairwise2_u7r2_smoke_gold.json",
        repo / "lab/qualification/specs/round6_pairwise2_u7r2_profile_inputs.json",
    ]


def test_cli_writer_refuses_existing_output_before_build(repo_root: Path):
    fake_repo = repo_root / ".test-tmp" / f"freeze-writer-{uuid.uuid4().hex}"
    outputs = _canonical_outputs(fake_repo)
    outputs[0].parent.mkdir(parents=True)
    outputs[0].write_text(json.dumps({"stale": True}), encoding="utf-8")
    try:
        with pytest.raises(FileExistsError, match="already exists"):
            build_and_write_round6_u7r2_freeze(
                repo=fake_repo,
                implementation_commit_sha="0" * 40,
                spec_path=outputs[0],
                schedule_path=outputs[1],
                smoke_prompt_path=outputs[2],
                smoke_gold_path=outputs[3],
                profile_inputs_path=outputs[4],
            )
    finally:
        outputs[0].unlink(missing_ok=True)
        outputs[0].parent.rmdir()
        outputs[0].parent.parent.rmdir()
        outputs[0].parent.parent.parent.rmdir()
        fake_repo.rmdir()


def test_cli_writer_rejects_noncanonical_overwrite_target_before_build(repo_root: Path):
    output_dir = repo_root / ".test-tmp" / f"freeze-writer-{uuid.uuid4().hex}"
    outputs = [output_dir / name for name in ("spec", "schedule", "prompt", "gold", "profile")]

    with pytest.raises(Round6FreezeError, match="exact canonical U7r2"):
        build_and_write_round6_u7r2_freeze(
            repo=repo_root,
            implementation_commit_sha="0" * 40,
            spec_path=outputs[0],
            schedule_path=outputs[1],
            smoke_prompt_path=outputs[2],
            smoke_gold_path=outputs[3],
            profile_inputs_path=outputs[4],
            overwrite=True,
        )


def test_atomic_create_never_replaces_file_created_after_preflight(repo_root: Path):
    output_dir = repo_root / ".test-tmp" / f"freeze-race-{uuid.uuid4().hex}"
    destination = output_dir / "spec.json"
    output_dir.mkdir(parents=True)
    assert not destination.exists()
    destination.write_bytes(b"concurrent-winner")
    try:
        with pytest.raises(FileExistsError):
            _atomic_create(destination, b"freeze-payload")
        assert destination.read_bytes() == b"concurrent-winner"
        assert not tuple(output_dir.glob("*.tmp"))
    finally:
        destination.unlink(missing_ok=True)
        output_dir.rmdir()
