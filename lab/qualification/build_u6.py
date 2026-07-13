"""Build the append-only, zero-spend Phase-1 U6 DRAFT evidence closure."""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lab.graders import grade
from lab.grounding import ground_answer
from lab.manifest import RunManifest
from lab.trace import TraceRecord, VerdictModel, message_stream_sha256, normalized_file_bytes

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .coverage import (
    VerifiedCoverageRegistry,
    assess_pairwise_coverage,
    load_verified_u5_coverage_registry,
)
from .health import (
    ExpectedArm,
    ExpectedPopulationProtocol,
    ExpectedRowKey,
    FamilyStructureEntry,
    FirstRowEvent,
    MessageStreamSidecarRow,
    SemanticPopulationEntry,
    SemanticPopulationLedger,
    TrainingExposureEntry,
    TrainingExposureInventory,
    _audit_payloads_with_verified_registry,
    pairwise_construction_tuple,
    pairwise_semantic_entity_keys,
    u6_load_bearing_dependencies,
)
from .models import ArtifactRef, AuthorityModel, ExecutionMode
from .outcomes import classify_episode_outcome
from .replay import replay_trace
from .source_snapshot import canonical_document_bytes
from .store import LocalAuthorityStore, atomic_write
from .u5_evidence import U5EvidenceManifest
from .u6_evidence import (
    U5_BLOCKERS,
    U5_BUNDLE_SHA256,
    U5_COMMIT_SHA,
    U5_EVIDENCE_MANIFEST_SHA256,
    U5_ROOT_FILE_SHA256,
    U6_DEPENDENCY_PATHS,
    U6_SUCCESSOR_SEQUENCE,
    U6BlockerRoute,
    U6CanaryReport,
    U6DependencyFile,
    U6DependencyInventory,
    U6EvidenceManifest,
    U6EvidenceRoot,
    U6MutationOutcome,
    U6MutationReport,
)
from .verify_u5 import restore_portable_bundle as restore_u5_portable_bundle
from .verify_u5 import verify_u5_evidence_root

TASK = "lift.pairwise2_118house"
RUN_ID = "phase1-pairwise2-u6-canary"
CELL = "u6_canary.jsonl"
SIDECAR = "u6_canary_messages.jsonl"
EXPECTED = "u6_expected_population.json"
FIRST_EVENT = "u6_first_row_event.json"
SPEC_SHA = sha256_digest({"schema": "phase1-pairwise2-u6-canary-spec/v1"})
ADMISSION_SHA = sha256_digest({"schema": "phase1-pairwise2-u6-canary-admission/v1"})


class U6BuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class BuiltU6Evidence:
    root: U6EvidenceRoot
    manifest: U6EvidenceManifest
    manifest_ref: ArtifactRef
    canary_report: U6CanaryReport
    mutation_report: U6MutationReport


@dataclass(frozen=True)
class _CanaryMaterials:
    row: TraceRecord
    row_payload: bytes
    sidecar: MessageStreamSidecarRow
    sidecar_payload: bytes
    inventory: TrainingExposureInventory
    inventory_payload: bytes
    protocol: ExpectedPopulationProtocol
    protocol_payload: bytes
    event: FirstRowEvent
    event_payload: bytes
    manifest: RunManifest
    registry: VerifiedCoverageRegistry
    replay: Any
    health: Any


def _pretty_artifact(store: LocalAuthorityStore, value: AuthorityModel) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(value))


def _compact_bytes(value: Any) -> bytes:
    return canonical_json_bytes(value) + b"\n"


def _compact_artifact(store: LocalAuthorityStore, value: Any) -> ArtifactRef:
    return store.put_bytes(_compact_bytes(value))


def _cas_ref(payload: bytes) -> ArtifactRef:
    digest = sha256_bytes(payload)
    return ArtifactRef(uri=f"cas://sha256/{digest}", sha256=digest, size_bytes=len(payload))


def _git_bytes(repo: Path, commit: str, relative: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{relative}"],
        check=False,
        capture_output=True,
    )
    if proc.returncode:
        raise U6BuildError(f"cannot read {relative!r} from the adopted U5 commit")
    return proc.stdout


def _verify_u5_identity(repo: Path, root_path: Path, bundle_path: Path) -> None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", U5_COMMIT_SHA],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode or proc.stdout.strip() != U5_COMMIT_SHA:
        raise U6BuildError("cannot resolve the exact adopted U5 commit")
    root_bytes = root_path.read_bytes()
    if sha256_bytes(root_bytes) != U5_ROOT_FILE_SHA256:
        raise U6BuildError("U5 root file identity differs from the adopted authority")
    committed = _git_bytes(
        repo, U5_COMMIT_SHA, "lab/qualification/registry/phase1_pairwise2_u5_draft.json"
    )
    if committed != root_bytes:
        raise U6BuildError("U5 root bytes differ from the adopted authority commit")
    if sha256_bytes(bundle_path.read_bytes()) != U5_BUNDLE_SHA256:
        raise U6BuildError("U5 portable bundle identity differs from the adopted authority")


def _message_stream(trajectory: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stream = []
    for index, step in enumerate(trajectory):
        call_id = f"u5-{index}"
        stream.extend(
            (
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": call_id,
                            "name": step["tool"],
                            "arguments": step["arguments"],
                        }
                    ],
                },
                {"role": "tool", "tool_use_id": call_id, "content": step["result"]},
            )
        )
    return stream


def _manifest(
    *, row_payload: bytes, protocol_payload: bytes, event_payload: bytes, sidecar_payload: bytes
) -> RunManifest:
    manifest = RunManifest(
        run_id=RUN_ID,
        params={"purpose": "zero-spend deterministic U6 machinery canary"},
        rollout_seed=0,
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes=(("task:phase1-pairwise2-u6-canary@1", SPEC_SHA),),
        experiment_spec_hash=SPEC_SHA,
        expected_population_file=EXPECTED,
        expected_population_sha256=sha256_bytes(protocol_payload),
        first_row_event_file=FIRST_EVENT,
        first_row_event_sha256=sha256_bytes(event_payload),
        resolved_qualification_closure_hash=ADMISSION_SHA,
        cell_files=[CELL],
        cell_file_hashes=((CELL, sha256_bytes(row_payload)),),
        cell_file_sizes=((CELL, len(row_payload)),),
        artifact_file_hashes=tuple(
            sorted(
                (
                    (EXPECTED, sha256_bytes(protocol_payload)),
                    (FIRST_EVENT, sha256_bytes(event_payload)),
                    (SIDECAR, sha256_bytes(sidecar_payload)),
                )
            )
        ),
        artifact_file_sizes=tuple(
            sorted(
                (
                    (EXPECTED, len(protocol_payload)),
                    (FIRST_EVENT, len(event_payload)),
                    (SIDECAR, len(sidecar_payload)),
                )
            )
        ),
    )
    manifest.qualification_authority_binding_hash = manifest._qualification_authority_digest()
    return manifest


def _event(protocol: ExpectedPopulationProtocol, row_payload: bytes) -> FirstRowEvent:
    lines = row_payload.splitlines()
    row_sha = sha256_bytes(lines[0]) if lines else sha256_bytes(b"")
    return FirstRowEvent(
        run_id=RUN_ID,
        expected_row_sha256=protocol.first_expected_row_sha256,
        row_sha256=row_sha,
        observed_at="2026-07-13T00:00:00Z",
        expected_population_sha256=sha256_bytes(protocol.canonical_bytes()),
        experiment_spec_sha256=SPEC_SHA,
        dependency_digest=protocol.first_row_dependency_digest,
    )


def _audit(
    materials: _CanaryMaterials | None,
    *,
    registry: VerifiedCoverageRegistry,
    row_payload: bytes,
    sidecar_payload: bytes,
    protocol: ExpectedPopulationProtocol,
    inventory: TrainingExposureInventory,
    event_payload: bytes | None = None,
    include_cell: bool = True,
    training_corpus_manifest_payloads: dict[str, bytes] | None = None,
    training_corpus_payloads: dict[str, bytes] | None = None,
    semantic_ledger_payloads: dict[str, bytes] | None = None,
    manifest_mutator: Callable[[RunManifest], None] | None = None,
):
    del materials
    protocol_payload = protocol.canonical_bytes()
    if event_payload is None:
        event_payload = canonical_json_bytes(_event(protocol, row_payload)) + b"\n"
    manifest = _manifest(
        row_payload=row_payload,
        protocol_payload=protocol_payload,
        event_payload=event_payload,
        sidecar_payload=sidecar_payload,
    )
    if manifest_mutator is not None:
        manifest_mutator(manifest)
    payloads = {SIDECAR: sidecar_payload}
    if include_cell:
        payloads[CELL] = row_payload
    return _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads=payloads,
        expected_population_bytes=protocol_payload,
        first_row_event_bytes=event_payload,
        training_exposure_inventory_bytes=inventory.canonical_bytes(),
        training_corpus_manifest_payloads=training_corpus_manifest_payloads or {},
        training_corpus_payloads=training_corpus_payloads or {},
        semantic_ledger_payloads=semantic_ledger_payloads or {},
        coverage_registry=registry,
    )


def _row_and_sidecar(
    row: TraceRecord, stream: list[dict[str, Any]], *, terminal_result_subtype: str | None = None
) -> tuple[bytes, MessageStreamSidecarRow, bytes]:
    row = row.model_copy(update={"message_stream_sha256": message_stream_sha256(stream)})
    row_payload = _compact_bytes(row)
    sidecar = MessageStreamSidecarRow(
        run_id=RUN_ID,
        template_id=TASK,
        instance_id=row.instance_id,
        rep=0,
        terminal_result_subtype=terminal_result_subtype,
        trace_row_sha256=sha256_bytes(row_payload[:-1]),
        message_stream_sha256=message_stream_sha256(stream),
        message_stream=stream,
    )
    return row_payload, sidecar, sidecar.canonical_bytes()


def _build_canary(
    repo: Path,
    store: LocalAuthorityStore,
    u5_root_path: Path,
    u5_bundle_path: Path,
    u5_manifest: U5EvidenceManifest,
    *,
    registry_loader=load_verified_u5_coverage_registry,
    authority_commit: str | None = U5_COMMIT_SHA,
    verified_registry=None,
    expected_registry_root_sha256: str | None = None,
    expected_registry_manifest_sha256: str | None = None,
) -> _CanaryMaterials:
    if verified_registry is None:
        registry_args = dict(
            root_path=u5_root_path,
            bundle_path=u5_bundle_path,
            store_path=store.root,
            repo=repo,
        )
        if authority_commit is not None:
            registry_args["authority_commit"] = authority_commit
        registry = registry_loader(**registry_args)
    else:
        if (
            not isinstance(verified_registry, VerifiedCoverageRegistry)
            or expected_registry_root_sha256 is None
            or expected_registry_manifest_sha256 is None
            or verified_registry.root_sha256 != expected_registry_root_sha256
            or verified_registry.manifest_sha256 != expected_registry_manifest_sha256
        ):
            raise U6BuildError("preverified coverage registry differs from pinned authority")
        registry = verified_registry
    binding_ref = u5_manifest.coverage_bindings[0]
    binding = registry.resolve(binding_ref.candidate_id)
    raw_trace = json.loads(store.get_bytes(binding_ref.u4_trace))
    prompt = raw_trace["public_input"]["prompt"]
    certificate = binding.authority.certificate
    params = {
        "person_a": certificate.ordered_people[0],
        "person_b": certificate.ordered_people[1],
        "congress": certificate.congress,
        "chamber": certificate.chamber,
    }
    trajectory = [
        {
            "tool": item["tool"],
            "arguments": item["arguments"],
            "result": item["observation_raw_text"],
        }
        for item in raw_trace["calls"]
    ]
    stream = _message_stream(trajectory)
    answer = binding.expected_answer
    if answer is None:
        raise U6BuildError("selected U5 canary binding lacks recomputed answer authority")
    coverage, records = assess_pairwise_coverage(
        params=params,
        prompt=prompt,
        trajectory=trajectory,
        authority=binding.authority,
        expectation=binding.expectation,
    )
    verdict = grade("fields", answer, answer, is_refusal=False)
    grounded = ground_answer(TASK, params, answer, records, coverage=coverage)
    verdict = dataclasses.replace(verdict, subscores={**verdict.subscores, "grounded": grounded})
    outcome = classify_episode_outcome(
        answer=answer,
        extras={"trajectory": trajectory, "result_subtype": "success"},
    )
    policy = {"model": "u6-zero-spend-authority-replay", "surface": "u5_portable_closure"}
    row = TraceRecord(
        trace_schema_version="u5",
        instance_id=f"{TASK}:u6-canary:{binding_ref.candidate_id}",
        template_id=TASK,
        tier="qualification_canary",
        params=params,
        prompt=prompt,
        gold=answer,
        grader="fields",
        is_refusal=False,
        policy=policy,
        solver_kind="agent",
        answer=answer,
        trajectory=trajectory,
        raw=json.dumps(answer, sort_keys=True),
        verdict=VerdictModel(
            passed=verdict.passed,
            score=verdict.score,
            feedback=verdict.feedback,
            subscores=verdict.subscores,
        ),
        seed=0,
        grading_contract_hash=sha256_digest({"authority": "u5", "kind": "grading"}),
        content_hash=sha256_digest({"authority": "u5", "kind": "content"}),
        dataset_fingerprint={"authority": "u5_portable_closure"},
        cost=0.0,
        result_subtype="success",
        execution_mode="production",
        admission_digest=ADMISSION_SHA,
        message_stream_sha256=message_stream_sha256(stream),
        outcome=outcome,
        coverage_assessment=coverage,
        coverage_candidate_id=binding_ref.candidate_id,
        coverage_manifest_sha256=registry.manifest_sha256,
    )
    row_payload, sidecar, sidecar_payload = _row_and_sidecar(
        row, stream, terminal_result_subtype="success"
    )
    inventory = TrainingExposureInventory(
        complete=True,
        entries=(
            TrainingExposureEntry(
                representation="base_primary",
                model_id=policy["model"],
                adapter_id=None,
                corpus_manifests=(),
                corpora=(),
                semantic_ledgers=(),
            ),
        ),
    )
    inventory_payload = inventory.canonical_bytes()
    inventory_ref = _cas_ref(inventory_payload)
    dependencies = u6_load_bearing_dependencies(repo)
    key = ExpectedRowKey(
        file_name=CELL,
        instance_id=row.instance_id,
        template_id=TASK,
        prompt_sha256=sha256_digest(row.prompt),
        params_sha256=sha256_digest(row.params),
        grader="fields",
        is_refusal=False,
        gold=answer,
        refusal_reason=None,
        policy_sha256=sha256_digest(policy),
        repeat=0,
        seed=0,
        family="answerable",
        representation="base_primary",
        semantic_entity_keys=pairwise_semantic_entity_keys(params),
        construction_tuple=pairwise_construction_tuple(params),
        message_stream_file=SIDECAR,
    )
    protocol = ExpectedPopulationProtocol(
        run_id=RUN_ID,
        experiment_spec_sha256=SPEC_SHA,
        declared_files=(CELL,),
        rows=(key,),
        statistical_unit="instance_level_majority_of_repetitions",
        expected_repetitions=1,
        pairing_keys=("family", "instance_id"),
        expected_arms=(
            ExpectedArm(
                representation="base_primary",
                policy_sha256=sha256_digest(policy),
                model_id=policy["model"],
                adapter_id=None,
            ),
        ),
        expected_families=("answerable",),
        expected_representations=("base_primary",),
        family_structure=(
            FamilyStructureEntry(
                family="answerable",
                required_representations=("base_primary",),
                minimum_instances=1,
            ),
        ),
        missingness_policy="typed_model_failures_included_apparatus_excluded",
        apparatus_exclusions=(
            "apparatus_failure",
            "evaluator_validator_failure",
            "tool_failure",
        ),
        pooling_policy="prohibited",
        pooling_justification="single-family zero-spend qualification canary",
        multiplicity_policy="no_multiplicity_single_family_canary",
        evaluation_semantic_entity_keys=pairwise_semantic_entity_keys(params),
        evaluation_construction_tuples=(pairwise_construction_tuple(params),),
        training_exposure_inventory=inventory_ref,
        first_expected_row_sha256=sha256_digest(key),
        load_bearing_dependencies=dependencies,
        first_row_dependency_digest=sha256_digest(dependencies),
    )
    protocol_payload = protocol.canonical_bytes()
    event = _event(protocol, row_payload)
    event_payload = canonical_json_bytes(event) + b"\n"
    manifest = _manifest(
        row_payload=row_payload,
        protocol_payload=protocol_payload,
        event_payload=event_payload,
        sidecar_payload=sidecar_payload,
    )
    replay = replay_trace(
        row,
        coverage_registry=registry,
        message_stream=stream,
        terminal_result_subtype="success",
        declared_gold=answer,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    health = _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads={CELL: row_payload, SIDECAR: sidecar_payload},
        expected_population_bytes=protocol_payload,
        first_row_event_bytes=event_payload,
        training_exposure_inventory_bytes=inventory_payload,
        training_corpus_manifest_payloads={},
        training_corpus_payloads={},
        semantic_ledger_payloads={},
        coverage_registry=registry,
    )
    if not replay.healthy or not health.healthy:
        raise U6BuildError(
            f"production-code canary failed: replay={replay.divergences} health={health.breaches}"
        )
    return _CanaryMaterials(
        row=row,
        row_payload=row_payload,
        sidecar=sidecar,
        sidecar_payload=sidecar_payload,
        inventory=inventory,
        inventory_payload=inventory_payload,
        protocol=protocol,
        protocol_payload=protocol_payload,
        event=event,
        event_payload=event_payload,
        manifest=manifest,
        registry=registry,
        replay=replay,
        health=health,
    )


def _health_outcome(name: str, expected: tuple[str, ...], artifact) -> U6MutationOutcome:
    missing = set(expected) - set(artifact.breaches)
    if artifact.healthy or missing:
        raise U6BuildError(f"mutation {name!r} survived; missing={sorted(missing)}")
    return U6MutationOutcome(
        name=name,
        rejection_mode="health_breach",
        expected_signals=tuple(sorted(expected)),
        observed_signals=tuple(sorted(artifact.breaches)),
    )


def _schema_outcome(name: str, field: str, protocol: ExpectedPopulationProtocol, value: Any):
    payload = protocol.model_dump(mode="json")
    payload[field] = value
    try:
        ExpectedPopulationProtocol.model_validate(payload)
    except Exception:
        signal = f"schema_rejected:{field}"
        return U6MutationOutcome(
            name=name,
            rejection_mode="schema_rejection",
            expected_signals=(signal,),
            observed_signals=(signal,),
        )
    raise U6BuildError(f"schema mutation {name!r} survived")


def _mutation_report(materials: _CanaryMaterials) -> U6MutationReport:
    row, base_stream = materials.row, materials.sidecar.message_stream

    def audit_payload(payload: bytes, **kwargs):
        return _audit(
            materials,
            registry=materials.registry,
            row_payload=payload,
            sidecar_payload=kwargs.pop("sidecar_payload", materials.sidecar_payload),
            protocol=kwargs.pop("protocol", materials.protocol),
            inventory=kwargs.pop("inventory", materials.inventory),
            **kwargs,
        )

    outcomes: dict[str, U6MutationOutcome] = {}
    outcomes["zero_rows"] = _health_outcome("zero_rows", ("zero_rows",), audit_payload(b""))
    outcomes["missing_row"] = _health_outcome(
        "missing_row", ("missing_row",), audit_payload(materials.row_payload, include_cell=False)
    )
    outcomes["duplicate_row"] = _health_outcome(
        "duplicate_row",
        ("duplicate_row",),
        audit_payload(materials.row_payload + materials.row_payload),
    )
    extra = row.model_copy(update={"instance_id": row.instance_id + ":extra"})
    outcomes["extra_row"] = _health_outcome(
        "extra_row",
        ("unexpected_row",),
        audit_payload(materials.row_payload + _compact_bytes(extra)),
    )
    outcomes["malformed_row"] = _health_outcome(
        "malformed_row", ("malformed_row",), audit_payload(b"{}\n")
    )
    outcomes["torn_row"] = _health_outcome(
        "torn_row", ("torn_or_malformed_row",), audit_payload(b'{"torn":')
    )
    outcomes["noncanonical_row"] = _health_outcome(
        "noncanonical_row",
        ("noncanonical_row",),
        audit_payload(b" " + materials.row_payload),
    )

    def wrong_hash(manifest: RunManifest) -> None:
        manifest.cell_file_hashes = ((CELL, "b" * 64),)

    outcomes["row_hash_divergence"] = _health_outcome(
        "row_hash_divergence",
        ("file_hash_mismatch",),
        audit_payload(materials.row_payload, manifest_mutator=wrong_hash),
    )

    stream = [{"role": "assistant", "content": [{"type": "text", "text": "done"}]}]
    divergent_row = row.model_copy(update={"message_stream_sha256": message_stream_sha256(stream)})
    divergent_payload, _, divergent_sidecar = _row_and_sidecar(divergent_row, stream)
    outcomes["message_stream_divergence"] = _health_outcome(
        "message_stream_divergence",
        ("replay_divergence",),
        audit_payload(divergent_payload, sidecar_payload=divergent_sidecar),
    )

    row_mutations = {
        "persisted_answer_divergence": row.model_copy(
            update={"answer": {"agreements": -1, "shared_events": row.gold["shared_events"]}}
        ),
        "persisted_verdict_divergence": row.model_copy(
            update={"verdict": row.verdict.model_copy(update={"passed": False, "score": 0.0})}
        ),
        "persisted_grounding_divergence": row.model_copy(
            update={
                "verdict": row.verdict.model_copy(
                    update={"subscores": {**row.verdict.subscores, "grounded": 0.0}}
                )
            }
        ),
        "persisted_outcome_divergence": row.model_copy(
            update={"outcome": row.outcome.model_copy(update={"code": "forged_completed"})}
        ),
    }
    for name, mutated in row_mutations.items():
        payload, _, sidecar_payload = _row_and_sidecar(mutated, base_stream)
        outcomes[name] = _health_outcome(
            name,
            ("replay_divergence",),
            audit_payload(payload, sidecar_payload=sidecar_payload),
        )

    unknown_outcome = row.outcome.model_copy(update={"result_subtype": "future_magic"})
    unknown = row.model_copy(update={"result_subtype": "future_magic", "outcome": unknown_outcome})
    unknown_payload, _, unknown_sidecar = _row_and_sidecar(unknown, base_stream)
    outcomes["unknown_result_subtype"] = _health_outcome(
        "unknown_result_subtype",
        ("unknown_result_subtype",),
        audit_payload(unknown_payload, sidecar_payload=unknown_sidecar),
    )

    moved = materials.protocol.load_bearing_dependencies[0].model_copy(update={"sha256": "b" * 64})
    moved_dependencies = (moved, *materials.protocol.load_bearing_dependencies[1:])
    moved_protocol = materials.protocol.model_copy(
        update={
            "load_bearing_dependencies": moved_dependencies,
            "first_row_dependency_digest": sha256_digest(moved_dependencies),
        }
    )
    outcomes["dependency_movement"] = _health_outcome(
        "dependency_movement",
        ("post_first_row_dependency_movement",),
        audit_payload(materials.row_payload, protocol=moved_protocol),
    )
    outcomes["missing_first_row_boundary"] = _health_outcome(
        "missing_first_row_boundary",
        ("first_row_boundary_unverified",),
        audit_payload(materials.row_payload, event_payload=b""),
    )

    semantic_entry = SemanticPopulationEntry(
        source_row_key=("u6-overlap", 0),
        template_id=TASK,
        semantic_entity_keys=materials.protocol.rows[0].semantic_entity_keys,
        construction_tuple=materials.protocol.rows[0].construction_tuple,
    )
    ledger = SemanticPopulationLedger(
        source_id="training-corpus:u6-overlap", entries=(semantic_entry,)
    )
    ledger_payload = ledger.canonical_bytes()
    ledger_ref = _cas_ref(ledger_payload)
    semantic_row = {
        "key": ["u6-overlap", 0],
        "template_id": TASK,
        "semantic_entity_keys": list(semantic_entry.semantic_entity_keys),
        "construction_tuple": list(semantic_entry.construction_tuple),
    }
    corpus_payload = canonical_json_bytes(semantic_row) + b"\n"
    corpus_ref = _cas_ref(corpus_payload)
    corpus_manifest_payload = (
        canonical_json_bytes(
            {
                "source_run_id": "u6-overlap",
                "corpus_sha256": corpus_ref.sha256,
                "corpus_size_bytes": len(corpus_payload),
                "semantic_population_ledger": [semantic_row],
                "semantic_population_sha256": sha256_bytes(canonical_json_bytes([semantic_row])),
                "semantic_population_artifact": {
                    "sha256": ledger_ref.sha256,
                    "size_bytes": ledger_ref.size_bytes,
                },
            }
        )
        + b"\n"
    )
    corpus_manifest_ref = _cas_ref(corpus_manifest_payload)
    overlap_inventory = TrainingExposureInventory(
        complete=True,
        entries=(
            TrainingExposureEntry(
                representation="base_primary",
                model_id=row.policy["model"],
                adapter_id="u6-overlap-adapter",
                corpus_manifests=(corpus_manifest_ref,),
                corpora=(corpus_ref,),
                semantic_ledgers=(ledger_ref,),
            ),
        ),
    )
    overlap_inventory_payload = overlap_inventory.canonical_bytes()
    inventory_ref = _cas_ref(overlap_inventory_payload)
    overlap_arm = materials.protocol.expected_arms[0].model_copy(
        update={"adapter_id": "u6-overlap-adapter"}
    )
    overlap_protocol = materials.protocol.model_copy(
        update={
            "expected_arms": (overlap_arm,),
            "training_exposure_inventory": inventory_ref,
        }
    )
    outcomes["split_overlap"] = _health_outcome(
        "split_overlap",
        ("split_invalid",),
        audit_payload(
            materials.row_payload,
            protocol=overlap_protocol,
            inventory=overlap_inventory,
            training_corpus_manifest_payloads={corpus_manifest_ref.uri: corpus_manifest_payload},
            training_corpus_payloads={corpus_ref.uri: corpus_payload},
            semantic_ledger_payloads={ledger_ref.uri: ledger_payload},
        ),
    )

    outcomes["apparatus_exclusion_policy_mutation"] = _schema_outcome(
        "apparatus_exclusion_policy_mutation",
        "apparatus_exclusions",
        materials.protocol,
        ("apparatus_failure",),
    )
    outcomes["pairing_key_mutation"] = _schema_outcome(
        "pairing_key_mutation", "pairing_keys", materials.protocol, ("instance_id",)
    )
    outcomes["statistical_unit_mutation"] = _schema_outcome(
        "statistical_unit_mutation",
        "statistical_unit",
        materials.protocol,
        "row_level",
    )
    return U6MutationReport(outcomes=tuple(outcomes[name] for name in sorted(outcomes)))


def _dependency_inventory(repo: Path, store: LocalAuthorityStore) -> U6DependencyInventory:
    files = []
    for relative in U6_DEPENDENCY_PATHS:
        path = repo / relative
        if not path.is_file():
            raise U6BuildError(f"U6 dependency {relative!r} is missing")
        payload = normalized_file_bytes(path)
        media = "text/x-python" if path.suffix == ".py" else "text/plain"
        files.append(
            U6DependencyFile(path=relative, artifact=store.put_bytes(payload, media_type=media))
        )
    return U6DependencyInventory(files=tuple(files))


def _blocker_routes() -> tuple[U6BlockerRoute, ...]:
    actions = {
        "boundary_evidence_incomplete": (
            "complete missing boundary strata under a successor U3 freeze"
        ),
        "fresh_post_predicate_population_required": (
            "draw a fresh population only after repaired predicates are committed"
        ),
        "frozen_ambiguity_candidates_invalid": (
            "replace pseudo-ambiguity candidates and refreeze task authority"
        ),
        "independent_reviewer_approvals_missing": (
            "obtain genuine independent technical and task/data approvals in U9"
        ),
        "model_visible_entity_exposure_policy_unresolved": (
            "freeze and audit model-visible entity exposure policy"
        ),
        "preregistered_authoritative_item_sample_missing": (
            "execute the preregistered authoritative item sample"
        ),
        "preregistered_authoritative_source_sample_incomplete": (
            "complete the missing authoritative source sample"
        ),
        "shortcut_policy_not_validated": ("validate and freeze the shortcut policy"),
        "task_semantic_authority_unresolved": (
            "resolve contested task semantics and refreeze U3 authority"
        ),
        "zero_shared_contract_conflict_unresolved": (
            "choose and freeze one zero-shared answer/refusal contract"
        ),
    }
    return tuple(
        U6BlockerRoute(
            blocker=blocker,
            owner=(
                "u9_external_review"
                if blocker == "independent_reviewer_approvals_missing"
                else "u3_successor"
            ),
            action=actions[blocker],
        )
        for blocker in U5_BLOCKERS
    )


def build_u6_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    u5_root_path: Path,
    u5_bundle_path: Path,
) -> BuiltU6Evidence:
    repo = repo.resolve()
    _verify_u5_identity(repo, u5_root_path, u5_bundle_path)
    restore_u5_portable_bundle(u5_bundle_path, store, u5_root_path)
    u5_root, u5_manifest, _ = verify_u5_evidence_root(
        u5_root_path,
        store,
        repo=repo,
        authority_commit=U5_COMMIT_SHA,
    )
    if u5_root.evidence_manifest.sha256 != U5_EVIDENCE_MANIFEST_SHA256:
        raise U6BuildError("U5 manifest identity differs from the adopted authority")
    if u5_manifest.blockers != U5_BLOCKERS:
        raise U6BuildError("U5 inherited blocker set differs from the adopted authority")

    canary = _build_canary(repo, store, u5_root_path, u5_bundle_path, u5_manifest)
    canary_report = U6CanaryReport(replay=canary.replay, health=canary.health)
    mutation_report = _mutation_report(canary)
    inventory = _dependency_inventory(repo, store)

    u5_root_ref = store.put_bytes(u5_root_path.read_bytes())
    u5_bundle_ref = store.put_bytes(u5_bundle_path.read_bytes(), media_type="application/zip")
    manifest = U6EvidenceManifest(
        u5_root=u5_root_ref,
        u5_bundle=u5_bundle_ref,
        canary_row=store.put_bytes(canary.row_payload),
        message_stream_sidecar=store.put_bytes(canary.sidecar_payload),
        expected_population=store.put_bytes(canary.protocol_payload),
        first_row_event=store.put_bytes(canary.event_payload),
        run_manifest=_compact_artifact(store, canary.manifest),
        training_exposure_inventory=store.put_bytes(canary.inventory_payload),
        canary_report=_pretty_artifact(store, canary_report),
        mutation_report=_pretty_artifact(store, mutation_report),
        dependency_inventory=_pretty_artifact(store, inventory),
        blockers=U5_BLOCKERS,
        blocker_routes=_blocker_routes(),
        successor_sequence=U6_SUCCESSOR_SEQUENCE,
    )
    manifest_ref = _pretty_artifact(store, manifest)
    root = U6EvidenceRoot(
        evidence_manifest=manifest_ref,
        blockers=U5_BLOCKERS,
        successor_sequence=U6_SUCCESSOR_SEQUENCE,
    )
    return BuiltU6Evidence(
        root=root,
        manifest=manifest,
        manifest_ref=manifest_ref,
        canary_report=canary_report,
        mutation_report=mutation_report,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--u5-root", type=Path, required=True)
    parser.add_argument("--u5-bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bundle-output", type=Path)
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    built = build_u6_evidence(
        repo=args.repo,
        store=store,
        u5_root_path=args.u5_root,
        u5_bundle_path=args.u5_bundle,
    )
    atomic_write(args.output, canonical_document_bytes(built.root))
    if args.bundle_output is not None:
        from .verify_u6 import create_portable_bundle

        create_portable_bundle(args.output, store, args.bundle_output)
    print(built.manifest_ref.sha256)
    print(len(built.mutation_report.outcomes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
