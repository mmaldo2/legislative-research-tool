"""U6 exact-population health: every defect must become a canonical hard breach."""

from __future__ import annotations

from pathlib import Path

import pytest

from lab.manifest import RunManifest
from lab.qualification.admission import (
    AdmissionDecision,
    AdmissionPurpose,
    AdmissionRequest,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.coverage import CoverageRegistryPaths, VerifiedCoverageRegistry
from lab.qualification.health import (
    DependencyFileRef,
    ExpectedArm,
    ExpectedPopulationProtocol,
    ExpectedRowKey,
    FamilyStructureEntry,
    FirstRowEvent,
    HealthInputError,
    MessageStreamSidecarRow,
    QualificationHealthArtifact,
    SemanticPopulationEntry,
    SemanticPopulationLedger,
    TrainingExposureEntry,
    TrainingExposureInventory,
    _audit_payloads_with_verified_registry,
    audit_qualified_payloads,
    health_exit_code,
    main,
    pairwise_construction_tuple,
    pairwise_semantic_entity_keys,
    u6_load_bearing_dependencies,
)
from lab.qualification.models import (
    AnswerDisposition,
    ArtifactRef,
    ComponentIdentity,
    ComponentKind,
    ComponentRef,
    EpisodeOutcome,
    ExecutionMode,
    OutcomeKind,
)
from lab.trace import TraceRecord, message_stream_sha256
from tests.test_lab.test_qualification_replay import (
    _message_stream as replay_message_stream,
)
from tests.test_lab.test_qualification_replay import (
    _registry as answerable_registry,
)
from tests.test_lab.test_qualification_replay import (
    _row as answerable_row,
)

H = "a" * 64
TASK = "lift.pairwise2_118house"
CELL = "cell.jsonl"
_DEFAULT_TERMINAL = object()


def _registry() -> VerifiedCoverageRegistry:
    return answerable_registry()


def _row() -> TraceRecord:
    row = answerable_row()
    stream = replay_message_stream(row.trajectory)
    return row.model_copy(update={"message_stream_sha256": message_stream_sha256(stream)})


def _dependencies() -> tuple[DependencyFileRef, ...]:
    return u6_load_bearing_dependencies()


def _training_inventory(row: TraceRecord) -> tuple[TrainingExposureInventory, ArtifactRef]:
    inventory = TrainingExposureInventory(
        complete=True,
        entries=(
            TrainingExposureEntry(
                representation="base_primary",
                model_id=row.policy["model"],
                adapter_id=None,
                corpus_manifests=(),
                semantic_ledgers=(),
                corpora=(),
            ),
        ),
    )
    payload = inventory.canonical_bytes()
    return inventory, ArtifactRef(
        uri=f"cas://sha256/{sha256_bytes(payload)}",
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
    )


def _protocol(row: TraceRecord, dependencies: tuple[DependencyFileRef, ...] | None = None):
    dependencies = dependencies or _dependencies()
    _inventory, inventory_ref = _training_inventory(row)
    key = ExpectedRowKey(
        file_name=CELL,
        instance_id=row.instance_id,
        template_id=row.template_id,
        prompt_sha256=sha256_digest(row.prompt),
        params_sha256=sha256_digest(row.params),
        grader=row.grader,
        is_refusal=row.is_refusal,
        gold=row.gold,
        refusal_reason=row.refusal_reason,
        policy_sha256=sha256_digest(row.policy),
        repeat=0,
        seed=row.seed,
        family="answerable",
        representation="base_primary",
        semantic_entity_keys=pairwise_semantic_entity_keys(row.params),
        construction_tuple=pairwise_construction_tuple(row.params),
        message_stream_file="stream.jsonl",
    )
    return ExpectedPopulationProtocol(
        run_id="u6test",
        experiment_spec_sha256=H,
        declared_files=(CELL,),
        rows=(key,),
        statistical_unit="instance_level_majority_of_repetitions",
        expected_repetitions=1,
        pairing_keys=("family", "instance_id"),
        expected_arms=(
            ExpectedArm(
                representation="base_primary",
                policy_sha256=sha256_digest(row.policy),
                model_id=row.policy["model"],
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
        apparatus_exclusions=("apparatus_failure", "evaluator_validator_failure", "tool_failure"),
        pooling_policy="prohibited",
        pooling_justification="single-family qualification canary",
        multiplicity_policy="no_multiplicity_single_family",
        evaluation_semantic_entity_keys=pairwise_semantic_entity_keys(row.params),
        evaluation_construction_tuples=(key.construction_tuple,),
        training_exposure_inventory=inventory_ref,
        first_expected_row_sha256=sha256_digest(key),
        load_bearing_dependencies=dependencies,
        first_row_dependency_digest=sha256_digest(dependencies),
    )


def _manifest(row_payload: bytes, protocol_payload: bytes) -> RunManifest:
    manifest = RunManifest(
        run_id="u6test",
        params={},
        rollout_seed=7,
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes=(("task:x@1", H),),
        experiment_spec_hash=H,
        expected_population_file="expected.json",
        expected_population_sha256=sha256_bytes(protocol_payload),
        resolved_qualification_closure_hash=H,
        qualification_authority_binding_hash=None,
        cell_files=[CELL],
        cell_file_hashes=((CELL, sha256_bytes(row_payload)),),
        cell_file_sizes=((CELL, len(row_payload)),),
        artifact_file_hashes=(("expected.json", sha256_bytes(protocol_payload)),),
        artifact_file_sizes=(("expected.json", len(protocol_payload)),),
    )
    manifest.qualification_authority_binding_hash = manifest._qualification_authority_digest()
    return manifest


def _first_event_payload(protocol, protocol_payload: bytes, row_payload: bytes) -> bytes:
    event = FirstRowEvent(
        run_id="u6test",
        expected_row_sha256=protocol.first_expected_row_sha256,
        row_sha256=sha256_bytes(row_payload.splitlines()[0]) if row_payload.splitlines() else H,
        observed_at="2026-07-12T00:00:00Z",
        expected_population_sha256=sha256_bytes(protocol_payload),
        experiment_spec_sha256=H,
        dependency_digest=protocol.first_row_dependency_digest,
    )
    return canonical_json_bytes(event) + b"\n"


def _bind_event(manifest: RunManifest, event_payload: bytes) -> None:
    name = "first-row.json"
    manifest.first_row_event_file = name
    manifest.first_row_event_sha256 = sha256_bytes(event_payload)
    hashes = dict(manifest.artifact_file_hashes)
    sizes = dict(manifest.artifact_file_sizes)
    hashes[name] = sha256_bytes(event_payload)
    sizes[name] = len(event_payload)
    manifest.artifact_file_hashes = tuple(sorted(hashes.items()))
    manifest.artifact_file_sizes = tuple(sorted(sizes.items()))


def _audit(
    row: TraceRecord | None = None,
    *,
    payload: bytes | None = None,
    protocol=None,
    semantic_ledger_payloads=None,
    training_corpus_manifest_payloads=None,
    training_inventory=None,
    training_corpus_payloads=None,
    extra_payloads=None,
    terminal_result_subtype=_DEFAULT_TERMINAL,
):
    row = row or _row()
    payload = payload if payload is not None else canonical_json_bytes(row) + b"\n"
    protocol = protocol or _protocol(row)
    protocol_payload = canonical_json_bytes(protocol) + b"\n"
    inventory, _inventory_ref = (
        (training_inventory, protocol.training_exposure_inventory)
        if training_inventory is not None
        else _training_inventory(row)
    )
    manifest = _manifest(payload, protocol_payload)
    event_payload = _first_event_payload(protocol, protocol_payload, payload)
    _bind_event(manifest, event_payload)
    stream = replay_message_stream(row.trajectory)
    canonical_row_payload = canonical_json_bytes(row)
    sidecar = MessageStreamSidecarRow(
        run_id="u6test",
        template_id=TASK,
        instance_id=row.instance_id,
        rep=0,
        terminal_result_subtype=(
            row.result_subtype
            if terminal_result_subtype is _DEFAULT_TERMINAL
            else terminal_result_subtype
        ),
        trace_row_sha256=sha256_bytes(canonical_row_payload),
        message_stream_sha256=message_stream_sha256(stream),
        message_stream=stream,
    )
    extra_payloads = {"stream.jsonl": sidecar.canonical_bytes(), **(extra_payloads or {})}
    artifact_hashes = dict(manifest.artifact_file_hashes)
    artifact_sizes = dict(manifest.artifact_file_sizes)
    for name, extra in extra_payloads.items():
        artifact_hashes[name] = sha256_bytes(extra)
        artifact_sizes[name] = len(extra)
    manifest.artifact_file_hashes = tuple(sorted(artifact_hashes.items()))
    manifest.artifact_file_sizes = tuple(sorted(artifact_sizes.items()))
    return _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads={CELL: payload, **extra_payloads},
        expected_population_bytes=protocol_payload,
        first_row_event_bytes=event_payload,
        training_exposure_inventory_bytes=inventory.canonical_bytes(),
        training_corpus_manifest_payloads=training_corpus_manifest_payloads or {},
        semantic_ledger_payloads=semantic_ledger_payloads or {},
        training_corpus_payloads=training_corpus_payloads or {},
        coverage_registry=_registry(),
    )


def test_healthy_exact_population_is_canonical_and_replayed():
    artifact = _audit()
    assert artifact.healthy
    assert artifact.observed_rows == artifact.expected_rows == 1
    assert artifact.breaches == ()
    assert health_exit_code(artifact) == 0
    assert canonical_json_bytes(artifact) + b"\n" == artifact.canonical_bytes()


def test_health_rejects_malformed_raw_message_stream():
    bad_stream = [
        {
            "role": "assistant",
            "content": [{"type": "tool_call", "id": "call-1", "name": "tool", "arguments": {}}],
        }
    ]
    row = _row().model_copy(update={"message_stream_sha256": message_stream_sha256(bad_stream)})
    sidecar = MessageStreamSidecarRow(
        run_id="u6test",
        template_id=TASK,
        instance_id=row.instance_id,
        rep=0,
        terminal_result_subtype=row.result_subtype,
        trace_row_sha256=sha256_bytes(canonical_json_bytes(row)),
        message_stream_sha256=message_stream_sha256(bad_stream),
        message_stream=bad_stream,
    )
    artifact = _audit(row=row, extra_payloads={"stream.jsonl": sidecar.canonical_bytes()})
    assert not artifact.healthy
    assert "replay_error" in artifact.breaches


def test_dependency_refs_reject_truncated_or_nonhex_hashes():
    with pytest.raises(ValueError, match="full lowercase SHA-256"):
        DependencyFileRef(path="lab/trace.py", sha256="abc", size_bytes=1)
    with pytest.raises(ValueError, match="full lowercase SHA-256"):
        DependencyFileRef(path="lab/trace.py", sha256="g" * 64, size_bytes=1)


def test_population_protocol_rejects_missing_arm_and_singleton_family():
    row = _row()
    base = _protocol(row)
    missing_arm = ExpectedArm(
        representation="trained_primary",
        policy_sha256="b" * 64,
        model_id="m-trained",
        adapter_id="adapter-1",
    )
    with pytest.raises(ValueError, match="expected arms differ"):
        ExpectedPopulationProtocol.model_validate(
            {**base.model_dump(), "expected_arms": (*base.expected_arms, missing_arm)}
        )
    guarded_family = base.family_structure[0].model_copy(update={"minimum_instances": 2})
    with pytest.raises(ValueError, match="instance floor"):
        ExpectedPopulationProtocol.model_validate(
            {**base.model_dump(), "family_structure": (guarded_family,)}
        )


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (b"", "zero_rows"),
        (b'{"torn":', "torn_or_malformed_row"),
        (b"{}\n", "malformed_row"),
        (b' {"x":1}\n', "malformed_row"),
    ],
)
def test_zero_torn_malformed_and_noncanonical_rows_fail(payload, code):
    artifact = _audit(payload=payload)
    assert not artifact.healthy
    assert code in artifact.breaches
    assert health_exit_code(artifact) != 0


def test_missing_extra_duplicate_and_file_hash_divergence_fail():
    row = _row()
    line = canonical_json_bytes(row) + b"\n"
    duplicate = _audit(payload=line + line)
    assert {"duplicate_row", "unexpected_row"} & set(duplicate.breaches)
    protocol = _protocol(row)
    protocol_payload = canonical_json_bytes(protocol) + b"\n"
    manifest = _manifest(line, protocol_payload)
    manifest.cell_files = ["different.jsonl"]
    manifest.cell_file_hashes = (("different.jsonl", sha256_bytes(line)),)
    manifest.cell_file_sizes = (("different.jsonl", len(line)),)
    artifact = _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads={"different.jsonl": line},
        expected_population_bytes=protocol_payload,
        first_row_event_bytes=_first_event_payload(protocol, protocol_payload, line),
        semantic_ledger_payloads={},
        coverage_registry=_registry(),
    )
    assert "file_population_mismatch" in artifact.breaches
    protocol_payload = canonical_json_bytes(_protocol(row)) + b"\n"
    manifest = _manifest(line, protocol_payload)
    manifest.cell_file_hashes = ((CELL, "b" * 64),)
    artifact = _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads={CELL: line},
        expected_population_bytes=protocol_payload,
        first_row_event_bytes=_first_event_payload(_protocol(row), protocol_payload, line),
        semantic_ledger_payloads={},
        coverage_registry=_registry(),
    )
    assert "file_hash_mismatch" in artifact.breaches


def test_split_overlap_and_dependency_movement_are_hard_breaches():
    row = _row()
    base = _protocol(row)
    entry = SemanticPopulationEntry(
        source_row_key=("train-row", 0),
        template_id=TASK,
        semantic_entity_keys=pairwise_semantic_entity_keys(row.params),
        construction_tuple=pairwise_construction_tuple(row.params),
    )
    ledger = SemanticPopulationLedger(source_id="training-corpus:train-corpus", entries=(entry,))
    ledger_payload = canonical_json_bytes(ledger) + b"\n"
    ledger_ref = ArtifactRef(
        uri=f"cas://sha256/{sha256_bytes(ledger_payload)}",
        sha256=sha256_bytes(ledger_payload),
        size_bytes=len(ledger_payload),
    )
    semantic_row = {
        "key": ["train-row", 0],
        "template_id": TASK,
        "semantic_entity_keys": list(entry.semantic_entity_keys),
        "construction_tuple": list(entry.construction_tuple),
    }
    raw_corpus_payload = canonical_json_bytes(semantic_row) + b"\n"
    raw_corpus_ref = ArtifactRef(
        uri=f"cas://sha256/{sha256_bytes(raw_corpus_payload)}",
        sha256=sha256_bytes(raw_corpus_payload),
        size_bytes=len(raw_corpus_payload),
    )
    corpus_payload = (
        canonical_json_bytes(
            {
                "source_run_id": "train-corpus",
                "corpus_sha256": raw_corpus_ref.sha256,
                "corpus_size_bytes": len(raw_corpus_payload),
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
    corpus_ref = ArtifactRef(
        uri=f"cas://sha256/{sha256_bytes(corpus_payload)}",
        sha256=sha256_bytes(corpus_payload),
        size_bytes=len(corpus_payload),
    )
    inventory = TrainingExposureInventory(
        complete=True,
        entries=(
            TrainingExposureEntry(
                representation="base_primary",
                model_id=row.policy["model"],
                corpora=(raw_corpus_ref,),
                adapter_id="adapter-1",
                corpus_manifests=(corpus_ref,),
                semantic_ledgers=(ledger_ref,),
            ),
        ),
    )
    inventory_payload = inventory.canonical_bytes()
    inventory_ref = ArtifactRef(
        uri=f"cas://sha256/{sha256_bytes(inventory_payload)}",
        sha256=sha256_bytes(inventory_payload),
        size_bytes=len(inventory_payload),
    )
    exposed_arm = base.expected_arms[0].model_copy(update={"adapter_id": "adapter-1"})
    contaminated = base.model_copy(
        update={
            "expected_arms": (exposed_arm,),
            "training_exposure_inventory": inventory_ref,
        }
    )
    artifact = _audit(
        protocol=contaminated,
        training_inventory=inventory,
        training_corpus_manifest_payloads={corpus_ref.uri: corpus_payload},
        training_corpus_payloads={raw_corpus_ref.uri: raw_corpus_payload},
        semantic_ledger_payloads={ledger_ref.uri: ledger_payload},
    )
    assert "split_invalid" in artifact.breaches
    assert "training_corpus_semantic_linkage_invalid" not in artifact.breaches

    stripped = canonical_json_bytes({**semantic_row, "semantic_entity_keys": []}) + b"\n"
    artifact = _audit(
        protocol=contaminated,
        training_inventory=inventory,
        training_corpus_manifest_payloads={corpus_ref.uri: corpus_payload},
        training_corpus_payloads={raw_corpus_ref.uri: stripped},
        semantic_ledger_payloads={ledger_ref.uri: ledger_payload},
    )
    assert "malformed_or_hash_divergent_training_corpus" in artifact.breaches
    assert "training_corpus_semantic_linkage_invalid" in artifact.breaches
    moved = base.load_bearing_dependencies[0].model_copy(update={"sha256": "b" * 64})
    moved_dependencies = (moved, *base.load_bearing_dependencies[1:])
    protocol = base.model_copy(
        update={
            "load_bearing_dependencies": moved_dependencies,
            "first_row_dependency_digest": sha256_digest(moved_dependencies),
        }
    )
    artifact = _audit(protocol=protocol)
    assert "post_first_row_dependency_movement" in artifact.breaches
    assert artifact.diagnostic_only


def test_unknown_subtype_and_persisted_replay_divergence_fail():
    row = _row()
    unknown_outcome = EpisodeOutcome(
        kind=OutcomeKind.APPARATUS_FAILURE,
        code="unknown_result_subtype",
        answer_disposition=AnswerDisposition.REFUSED,
        claim_excluded=True,
        result_subtype="future_magic",
    )
    unknown = row.model_copy(update={"result_subtype": "future_magic", "outcome": unknown_outcome})
    assert "unknown_result_subtype" in _audit(unknown, terminal_result_subtype=None).breaches
    forged = row.model_copy(
        update={"verdict": row.verdict.model_copy(update={"passed": False, "score": 0.0})}
    )
    assert "replay_divergence" in _audit(forged).breaches

    wrong_admission = row.model_copy(update={"admission_digest": "b" * 64})
    assert "claim_ineligible_row" in _audit(wrong_admission).breaches


def test_protocol_and_rows_require_terminal_newline_and_no_extra_files():
    row = _row()
    line = canonical_json_bytes(row) + b"\n"
    protocol = _protocol(row)
    bare = canonical_json_bytes(protocol)
    artifact = _audit_payloads_with_verified_registry(
        manifest=_manifest(line, bare),
        file_payloads={CELL: line, "extra.jsonl": line},
        expected_population_bytes=bare,
        first_row_event_bytes=b"",
        semantic_ledger_payloads={},
        coverage_registry=_registry(),
    )
    assert "noncanonical_expected_population" in artifact.breaches
    assert "undeclared_file_payload" in artifact.breaches


def test_cli_exit_contract_is_nonzero_on_breach():
    assert health_exit_code(_audit(payload=b"")) == 1


def test_historical_rows_remain_diagnostic_only():
    legacy = _row().model_copy(
        update={
            "trace_schema_version": "v2",
            "outcome": None,
            "coverage_assessment": None,
            "coverage_candidate_id": None,
            "coverage_manifest_sha256": None,
        }
    )
    artifact = _audit(legacy)
    assert "historical_diagnostic_only" in artifact.breaches
    assert artifact.diagnostic_only
    assert not artifact.healthy


def test_message_stream_sidecar_must_reconstruct_the_persisted_trajectory():
    stream = [{"role": "assistant", "content": [{"type": "text", "text": "refuse"}]}]
    row = _row().model_copy(update={"message_stream_sha256": message_stream_sha256(stream)})
    base = _protocol(row)
    expected = base.rows[0].model_copy(update={"message_stream_file": "stream.jsonl"})
    protocol = base.model_copy(
        update={"rows": (expected,), "first_expected_row_sha256": sha256_digest(expected)}
    )
    row_payload = canonical_json_bytes(row) + b"\n"
    sidecar = MessageStreamSidecarRow(
        run_id="u6test",
        template_id=TASK,
        instance_id=row.instance_id,
        rep=0,
        terminal_result_subtype=None,
        trace_row_sha256=sha256_bytes(row_payload[:-1]),
        message_stream_sha256=message_stream_sha256(stream),
        message_stream=stream,
    )
    sidecar_payload = canonical_json_bytes(sidecar) + b"\n"
    artifact = _audit(
        row,
        protocol=protocol,
        extra_payloads={"stream.jsonl": sidecar_payload},
    )
    assert not artifact.healthy
    assert "replay_divergence" in artifact.breaches


def test_missing_first_row_boundary_and_unbound_artifact_are_hard_breaches():
    row = _row()
    line = canonical_json_bytes(row) + b"\n"
    protocol = _protocol(row)
    protocol_payload = canonical_json_bytes(protocol) + b"\n"
    manifest = _manifest(line, protocol_payload)
    manifest.artifact_file_hashes = tuple(
        sorted((*manifest.artifact_file_hashes, ("spend.jsonl", sha256_bytes(b"x\n"))))
    )
    manifest.artifact_file_sizes = tuple(
        sorted((*manifest.artifact_file_sizes, ("spend.jsonl", 2)))
    )
    artifact = _audit_payloads_with_verified_registry(
        manifest=manifest,
        file_payloads={CELL: line},
        expected_population_bytes=protocol_payload,
        first_row_event_bytes=b"",
        semantic_ledger_payloads={},
        coverage_registry=_registry(),
    )
    assert "first_row_boundary_unverified" in artifact.breaches
    assert "missing_file_payload" in artifact.breaches
    assert artifact.diagnostic_only


def _signed_public_decision(
    manifest: RunManifest,
    protocol_payload: bytes,
    event_payload: bytes,
    inventory_payload: bytes,
    *,
    extra_components: tuple[ComponentRef, ...] = (),
):
    task = ComponentRef(
        component=ComponentIdentity(kind=ComponentKind.TASK, name="x", version="1"),
        record=ArtifactRef(uri=f"cas://sha256/{H}", sha256=H, size_bytes=1),
    )
    components = tuple(
        sorted(
            (task, *extra_components),
            key=lambda item: (
                item.component.kind.value,
                item.component.name,
                item.component.version,
            ),
        )
    )
    payloads = (protocol_payload, event_payload, inventory_payload)
    input_artifacts = tuple(
        sorted(
            (
                ArtifactRef(
                    uri=f"cas://sha256/{sha256_bytes(payload)}",
                    sha256=sha256_bytes(payload),
                    size_bytes=len(payload),
                )
                for payload in payloads
            ),
            key=lambda ref: (ref.uri, ref.sha256, ref.size_bytes, ref.media_type),
        )
    )
    request = AdmissionRequest(
        purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        execution_mode=ExecutionMode.PRODUCTION,
        components=components,
        output_namespace="lab/runs/u6test",
        experiment_spec_hash=manifest.experiment_spec_hash,
        spec_committed=True,
        repository_clean=True,
        input_artifacts=input_artifacts,
        run_id=manifest.run_id,
    )
    return AdmissionDecision(
        request=request,
        issued_at="2026-07-13T00:00:00Z",
        diagnostic_only=False,
        resolved_closure_hashes=(),
        observed_heads=(),
        authorization_digest=manifest.resolved_qualification_closure_hash,
        authority_id="u6-test-authority",
        authority_bundle_digest=H,
        authority_source="test",
        workspace_root=str(Path(__file__).resolve().parents[2]),
    )


def test_public_signed_health_admission_binds_every_authority_layer(monkeypatch, tmp_path):
    row = _row()
    line = canonical_json_bytes(row) + b"\n"
    protocol = _protocol(row)
    protocol_payload = protocol.canonical_bytes()
    inventory, inventory_ref = _training_inventory(row)
    inventory_payload = inventory.canonical_bytes()
    event_payload = _first_event_payload(protocol, protocol_payload, line)
    manifest = _manifest(line, protocol_payload)
    _bind_event(manifest, event_payload)
    stream = replay_message_stream(row.trajectory)
    sidecar = MessageStreamSidecarRow(
        run_id=manifest.run_id,
        template_id=TASK,
        instance_id=row.instance_id,
        rep=0,
        terminal_result_subtype=row.result_subtype,
        trace_row_sha256=sha256_bytes(canonical_json_bytes(row)),
        message_stream_sha256=message_stream_sha256(stream),
        message_stream=stream,
    )
    stream_payload = sidecar.canonical_bytes()
    manifest.artifact_file_hashes = tuple(
        sorted((*manifest.artifact_file_hashes, ("stream.jsonl", sha256_bytes(stream_payload))))
    )
    manifest.artifact_file_sizes = tuple(
        sorted((*manifest.artifact_file_sizes, ("stream.jsonl", len(stream_payload))))
    )
    decision = _signed_public_decision(manifest, protocol_payload, event_payload, inventory_payload)
    active_decision = [decision]
    monkeypatch.setattr(
        "lab.qualification.admission.enforce_admission",
        lambda *_args, **_kwargs: active_decision[0],
    )
    monkeypatch.setattr(
        "lab.qualification.health.load_verified_u5_coverage_registry",
        lambda **_kwargs: _registry(),
    )
    paths = CoverageRegistryPaths(
        root_path=tmp_path / "root.json",
        bundle_path=tmp_path / "bundle.zip",
        store_path=tmp_path / "store",
        repo=Path(__file__).resolve().parents[2],
        authority_commit="ab0533df926bf2219d9f606da1955a6a3fd943e2",
    )

    def audit(selected_manifest=manifest):
        return audit_qualified_payloads(
            manifest=selected_manifest,
            file_payloads={CELL: line, "stream.jsonl": stream_payload},
            expected_population_bytes=protocol_payload,
            first_row_event_bytes=event_payload,
            training_exposure_inventory_bytes=inventory_payload,
            training_corpus_manifest_payloads={},
            semantic_ledger_payloads={},
            training_corpus_payloads={},
            coverage_registry_paths=paths,
            admission_controller=object(),
            admission_decision=active_decision[0],
        )

    assert audit().healthy

    for omitted_digest in (sha256_bytes(protocol_payload), sha256_bytes(event_payload)):
        active_decision[0] = decision.model_copy(
            update={
                "request": decision.request.model_copy(
                    update={
                        "input_artifacts": tuple(
                            ref
                            for ref in decision.request.input_artifacts
                            if ref.sha256 != omitted_digest
                        )
                    }
                )
            }
        )
        with pytest.raises(HealthInputError, match="population lifecycle inputs"):
            audit()

    for field, value in (("run_id", "other-run"), ("experiment_spec_hash", "b" * 64)):
        active_decision[0] = decision.model_copy(
            update={"request": decision.request.model_copy(update={field: value})}
        )
        with pytest.raises(HealthInputError, match="manifest differs"):
            audit()

    active_decision[0] = decision.model_copy(update={"authorization_digest": "b" * 64})
    with pytest.raises(HealthInputError, match="manifest differs"):
        audit()

    active_decision[0] = decision
    bad_records = manifest.model_copy(
        update={"qualification_record_hashes": (("task:x@1", "b" * 64),)}
    )
    with pytest.raises(HealthInputError, match="qualification records"):
        audit(bad_records)

    active_decision[0] = decision

    active_decision[0] = decision.model_copy(
        update={
            "request": decision.request.model_copy(
                update={
                    "input_artifacts": tuple(
                        ref for ref in decision.request.input_artifacts if ref != inventory_ref
                    )
                }
            )
        }
    )
    with pytest.raises(HealthInputError, match="training exposure authority"):
        audit()

    adapter_record = ArtifactRef(uri=f"cas://sha256/{'b' * 64}", sha256="b" * 64, size_bytes=1)
    adapter = ComponentRef(
        component=ComponentIdentity(
            kind=ComponentKind.MODEL_ADAPTER, name="unexpected-adapter", version="1"
        ),
        record=adapter_record,
    )
    active_decision[0] = _signed_public_decision(
        manifest,
        protocol_payload,
        event_payload,
        inventory_payload,
        extra_components=(adapter,),
    )
    adapter_manifest = manifest.model_copy(
        update={
            "qualification_record_hashes": tuple(
                sorted(
                    (
                        *manifest.qualification_record_hashes,
                        ("model_adapter:unexpected-adapter@1", "b" * 64),
                    )
                )
            )
        }
    )
    with pytest.raises(HealthInputError, match="signed adapter qualification"):
        audit(adapter_manifest)


def test_public_snapshot_rejects_unpinned_or_alternate_coverage_authority(tmp_path):
    row = _row()
    line = canonical_json_bytes(row) + b"\n"
    protocol = _protocol(row)
    inventory, _inventory_ref = _training_inventory(row)
    protocol_payload = canonical_json_bytes(protocol) + b"\n"
    event = _first_event_payload(protocol, protocol_payload, line)
    with pytest.raises(HealthInputError, match="alternate repository"):
        audit_qualified_payloads(
            manifest=_manifest(line, protocol_payload),
            file_payloads={CELL: line},
            expected_population_bytes=protocol_payload,
            first_row_event_bytes=event,
            training_exposure_inventory_bytes=inventory.canonical_bytes(),
            training_corpus_manifest_payloads={},
            semantic_ledger_payloads={},
            training_corpus_payloads={},
            coverage_registry_paths=CoverageRegistryPaths(
                root_path=tmp_path / "root.json",
                bundle_path=tmp_path / "bundle.zip",
                store_path=tmp_path / "store",
                repo=tmp_path,
                authority_commit="ab0533df926bf2219d9f606da1955a6a3fd943e2",
            ),
            admission_controller=None,
            admission_decision=None,
        )
    repo = Path(__file__).resolve().parents[2]
    with pytest.raises(HealthInputError, match="exact committed U5 predecessor"):
        audit_qualified_payloads(
            manifest=_manifest(line, protocol_payload),
            file_payloads={CELL: line},
            expected_population_bytes=protocol_payload,
            first_row_event_bytes=event,
            training_exposure_inventory_bytes=inventory.canonical_bytes(),
            training_corpus_manifest_payloads={},
            semantic_ledger_payloads={},
            training_corpus_payloads={},
            coverage_registry_paths=CoverageRegistryPaths(
                root_path=tmp_path / "root.json",
                bundle_path=tmp_path / "bundle.zip",
                store_path=tmp_path / "store",
                repo=repo,
                authority_commit=None,
            ),
            admission_controller=None,
            admission_decision=None,
        )


def test_main_returns_nonzero_on_pre_artifact_failure(tmp_path):
    output = tmp_path / "health.json"
    code = main(
        [
            "--manifest",
            str(tmp_path / "missing-manifest.json"),
            "--rows-root",
            str(tmp_path),
            "--expected-population",
            str(tmp_path / "missing-expected.json"),
            "--first-row-event",
            str(tmp_path / "missing-event.json"),
            "--training-exposure-inventory",
            str(tmp_path / "missing-training-inventory.json"),
            "--coverage-root",
            str(tmp_path / "root.json"),
            "--coverage-bundle",
            str(tmp_path / "bundle.zip"),
            "--coverage-store",
            str(tmp_path / "store"),
            "--output",
            str(output),
        ]
    )
    assert code != 0
    artifact = QualificationHealthArtifact.model_validate_json(output.read_bytes())
    assert artifact.breaches == ("pre_artifact_input_failure",)
    assert output.read_bytes() == artifact.canonical_bytes()
