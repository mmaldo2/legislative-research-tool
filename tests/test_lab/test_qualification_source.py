from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from lab.qualification.models import ArtifactRef
from lab.qualification.source_snapshot import (
    TRAINING_MANIFESTS,
    Phase1EvidenceManifest,
    SourceSnapshotError,
    build_source_snapshot,
    load_phase1_spec,
    load_source_snapshot,
    load_training_entity_census,
    phase1_dependency_digests,
    phase1_window_health,
    validate_phase1_dependency_contract,
    validate_phase1_schema_material,
)


def _rows() -> list[dict]:
    return [
        {
            "table": "sessions",
            "identity": "s118",
            "values": {
                "id": "s118",
                "identifier": "118",
                "jurisdiction_id": "us",
                "end_date": "2025-01-03",
            },
        },
        {
            "table": "bills",
            "identity": "b1",
            "values": {
                "id": "b1",
                "session_id": "s118",
                "jurisdiction_id": "us",
                "identifier": "HR1",
                "source_urls": ["https://example.invalid/b1"],
            },
        },
        {
            "table": "vote_events",
            "identity": "e1",
            "values": {
                "id": "e1",
                "bill_id": "b1",
                "chamber": "house",
                "vote_date": "2023-01-04",
                "yes_count": 1,
                "no_count": 1,
                "other_count": 0,
            },
        },
        {
            "table": "people",
            "identity": "A000001",
            "values": {
                "id": "A000001",
                "name": "Rep. Able, Alice [D-AA-1]",
                "bioguide_id": "A000001",
                "party": "D",
            },
        },
        {
            "table": "people",
            "identity": "B000001",
            "values": {
                "id": "B000001",
                "name": "Rep. Baker, Bob [R-BB-2]",
                "bioguide_id": "B000001",
                "party": "R",
            },
        },
        {
            "table": "vote_records",
            "identity": "e1|A000001",
            "values": {
                "id": 1,
                "vote_event_id": "e1",
                "person_id": "A000001",
                "option": "yea",
            },
        },
        {
            "table": "vote_records",
            "identity": "e1|B000001",
            "values": {
                "id": 2,
                "vote_event_id": "e1",
                "person_id": "B000001",
                "option": "nay",
            },
        },
    ]


def _dependencies() -> dict[str, str]:
    return {
        "schema": "1" * 64,
        "migrations": "2" * 64,
        "ingest_code": "3" * 64,
        "production_gold_query": "4" * 64,
        "public_tool_queries": "5" * 64,
        "qualification_code": "9" * 64,
        "precompute_code": "6" * 64,
        "precompute_config": "7" * 64,
        "precompute_output": "8" * 64,
    }


def test_snapshot_is_order_independent_and_content_sensitive():
    first = build_source_snapshot(_rows(), dependency_digests=_dependencies())
    reordered = build_source_snapshot(list(reversed(_rows())), dependency_digests=_dependencies())
    assert first.payload == reordered.payload
    assert first.manifest.snapshot.sha256 == reordered.manifest.snapshot.sha256

    changed = deepcopy(_rows())
    changed[-1]["values"]["option"] = "yea"
    edited = build_source_snapshot(changed, dependency_digests=_dependencies())
    assert edited.manifest.snapshot.sha256 != first.manifest.snapshot.sha256
    assert edited.manifest.row_count == first.manifest.row_count


def test_snapshot_round_trips_without_database_and_binds_exact_lineage():
    built = build_source_snapshot(_rows(), dependency_digests=_dependencies())
    assert built.payload.startswith(b'{"identity"')
    assert built.manifest.snapshot.media_type == "application/x-ndjson"
    assert built.manifest.snapshot.sha256 == built.manifest.uncompressed_sha256
    snapshot = load_source_snapshot(built.manifest, built.payload)
    assert snapshot.row("vote_records", "e1|A000001")["option"] == "yea"
    ref = snapshot.ref("vote_records", "e1|A000001")
    assert ref.identity == "e1|A000001"
    assert len(ref.row_sha256) == 64
    assert snapshot.manifest.execution_mode == "qualification_only"
    assert snapshot.manifest.claim_eligible is False


def test_snapshot_rejects_duplicates_unknown_tables_and_missing_foreign_rows():
    with pytest.raises(SourceSnapshotError, match="duplicate source row"):
        build_source_snapshot(_rows() + [_rows()[-1]], dependency_digests=_dependencies())

    unknown = _rows() + [{"table": "ambient", "identity": "x", "values": {"id": "x"}}]
    with pytest.raises(SourceSnapshotError, match="undeclared source table"):
        build_source_snapshot(unknown, dependency_digests=_dependencies())

    missing_person = [
        row for row in _rows() if not (row["table"] == "people" and row["identity"] == "A000001")
    ]
    with pytest.raises(SourceSnapshotError, match="missing people row"):
        build_source_snapshot(missing_person, dependency_digests=_dependencies())


def test_snapshot_rejects_missing_or_ambient_dependency_inputs():
    missing = _dependencies()
    del missing["public_tool_queries"]
    with pytest.raises(SourceSnapshotError, match="dependency inventory"):
        build_source_snapshot(_rows(), dependency_digests=missing)

    extra = {**_dependencies(), "secret_file": "9" * 64}
    with pytest.raises(SourceSnapshotError, match="undeclared dependency"):
        build_source_snapshot(_rows(), dependency_digests=extra)


def test_dependency_contract_rejects_undeclared_table_file_service_and_literal():
    gold = """
def gold():
    query = "FROM vote_records JOIN vote_events JOIN bills JOIN sessions WHERE x IN ('yea','nay')"
CONGRESS = '118'
CHAMBER = 'house'
"""
    tool = "Person VoteRecord VoteEvent Bill LegislativeSession"
    validate_phase1_dependency_contract(gold_source=gold, tool_source=tool)
    with pytest.raises(SourceSnapshotError, match="table/model"):
        validate_phase1_dependency_contract(gold_source=gold + " JOIN secrets", tool_source=tool)
    with pytest.raises(SourceSnapshotError, match="file access"):
        validate_phase1_dependency_contract(gold_source=gold, tool_source=tool + "; open('x')")
    with pytest.raises(SourceSnapshotError, match="service"):
        validate_phase1_dependency_contract(gold_source=gold, tool_source=tool + "; requests.get")
    with pytest.raises(SourceSnapshotError, match="literal"):
        validate_phase1_dependency_contract(gold_source=gold.replace("118", ""), tool_source=tool)
    with pytest.raises(SourceSnapshotError, match="undeclared gold literal"):
        validate_phase1_dependency_contract(
            gold_source=gold.replace("'nay'", "'nay','present'"), tool_source=tool
        )


def test_actual_precompute_output_moves_dependency_identity():
    first = phase1_dependency_digests(
        repo_root=Path.cwd(), schema_material={}, precompute_output={"complete_events": ["e1"]}
    )
    second = phase1_dependency_digests(
        repo_root=Path.cwd(), schema_material={}, precompute_output={"complete_events": ["e2"]}
    )
    assert first["precompute_output"] != second["precompute_output"]


def test_evidence_builder_restores_connection_session_on_success_and_failure(monkeypatch):
    import lab.qualification.source_snapshot as source

    class FakeConnection:
        readonly = False
        isolation_level = 1

        def __init__(self):
            self.calls = []

        def rollback(self):
            self.calls.append(("rollback",))

        def set_session(self, **kwargs):
            self.calls.append(("set_session", kwargs))
            self.readonly = kwargs.get("readonly")
            self.isolation_level = kwargs.get("isolation_level")

    conn = FakeConnection()
    monkeypatch.setattr(source, "_build_phase1_evidence", lambda *args, **kwargs: "ok")
    assert (
        source.build_phase1_evidence(
            conn, repo_root=Path.cwd(), store=object(), clerk_cache=Path("unused")
        )
        == "ok"
    )
    assert conn.readonly is False and conn.isolation_level == 1

    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(source, "_build_phase1_evidence", fail)
    with pytest.raises(RuntimeError, match="boom"):
        source.build_phase1_evidence(
            conn, repo_root=Path.cwd(), store=object(), clerk_cache=Path("unused")
        )
    assert conn.readonly is False and conn.isolation_level == 1


def _live_rows() -> list[dict]:
    rows = deepcopy(_rows())
    event_id = "us-house-118-2023-0001"
    rows[2]["identity"] = event_id
    rows[2]["values"]["id"] = event_id
    for row in rows:
        if row["table"] == "vote_records":
            row["identity"] = f"{event_id}|{row['values']['person_id']}"
            row["values"]["vote_event_id"] = event_id
    return rows


def test_window_health_rejects_invalid_event_date_and_option():
    assert phase1_window_health(_live_rows())["reconciliation_mismatches"] == 0
    bad_date = _live_rows()
    bad_date[2]["values"]["vote_date"] = "2024-01-04"
    with pytest.raises(SourceSnapshotError, match="disagrees with its vote date"):
        phase1_window_health(bad_date)
    bad_option = _live_rows()
    bad_option[-1]["values"]["option"] = "paired"
    with pytest.raises(SourceSnapshotError, match="invalid option"):
        phase1_window_health(bad_option)


def test_live_schema_requires_natural_key_and_foreign_keys():
    columns = [
        {"table": table, "column": column}
        for table, column in (
            ("people", "id"),
            ("people", "name"),
            ("sessions", "id"),
            ("sessions", "identifier"),
            ("bills", "id"),
            ("bills", "session_id"),
            ("vote_events", "id"),
            ("vote_events", "bill_id"),
            ("vote_records", "vote_event_id"),
            ("vote_records", "person_id"),
            ("vote_records", "option"),
        )
    ]
    constraints = [
        {"table": "vote_records", "definition": "UNIQUE (vote_event_id, person_id)"},
        {"table": "bills", "definition": "FOREIGN KEY (session_id) REFERENCES sessions(id)"},
        {"table": "vote_events", "definition": "FOREIGN KEY (bill_id) REFERENCES bills(id)"},
        {
            "table": "vote_records",
            "definition": "FOREIGN KEY (vote_event_id) REFERENCES vote_events(id)",
        },
        {
            "table": "vote_records",
            "definition": "FOREIGN KEY (person_id) REFERENCES people(id)",
        },
    ]
    validate_phase1_schema_material({"columns": columns, "constraints": constraints})
    with pytest.raises(SourceSnapshotError, match="semantic unique constraint"):
        validate_phase1_schema_material({"columns": columns, "constraints": constraints[1:]})


def test_phase1_spec_is_canonical_and_evidence_cannot_promote():
    spec, _ = load_phase1_spec(Path("lab/qualification/specs/phase1_pairwise2_v1.json"))
    assert spec.claim_eligible is False and spec.semantic_authority_status == "unresolved"
    ref = ArtifactRef(uri="cas://sha256/" + "a" * 64, sha256="a" * 64, size_bytes=1)
    with pytest.raises(ValueError, match="cannot promote"):
        Phase1EvidenceManifest(
            source_snapshot=ref,
            source_manifest=ref,
            base_spec=ref,
            effective_spec=ref,
            candidate_ledger=ref,
            regenerated_items=ref,
            method_audit=ref,
            boundary_audit=ref,
            authoritative_source_audit=ref,
            dependency_inventory=ref,
            training_inputs=(),
            historical_intake=(ref,),
            qualification_state="qualified",
            blockers=("still-blocked",),
        )


def test_checked_in_u3_bundle_verifies_offline_under_current_schemas(tmp_path):
    from lab.qualification.gold_audit import PairwiseMethodAudit
    from lab.qualification.source_snapshot import (
        canonical_document_bytes,
        verify_phase1_evidence_root,
    )
    from lab.qualification.store import LocalAuthorityStore
    from lab.qualification.verify_u3 import restore_portable_bundle

    root = Path("lab/qualification/registry/phase1_pairwise2_u3_draft.json")
    bundle = Path("lab/qualification/portable/phase1_pairwise2_u3_draft.zip")
    store = LocalAuthorityStore(tmp_path / "cas")
    restore_portable_bundle(bundle, store)
    verified_root, manifest, regenerated = verify_phase1_evidence_root(root, store)
    assert verified_root.qualification_state == "draft"
    assert "preregistered_authoritative_item_sample_missing" in manifest.blockers
    assert len(regenerated) == 30

    empty_audit = PairwiseMethodAudit(
        source_snapshot_sha256=manifest.source_snapshot.sha256,
        items=(),
        passed=True,
    )
    empty_ref = store.put_bytes(canonical_document_bytes(empty_audit))
    bad_manifest_ref = store.put_bytes(
        canonical_document_bytes(manifest.model_copy(update={"method_audit": empty_ref}))
    )
    bad_root = verified_root.model_copy(update={"evidence_manifest": bad_manifest_ref})
    bad_root_path = tmp_path / "bad-root.json"
    bad_root_path.write_bytes(canonical_document_bytes(bad_root))
    with pytest.raises(SourceSnapshotError, match="method audit population"):
        verify_phase1_evidence_root(bad_root_path, store)


def test_training_census_separates_targets_from_model_visible_entities(tmp_path):
    for index, manifest_name in enumerate(TRAINING_MANIFESTS):
        corpus_name = f"corpus-{index}.jsonl"
        (tmp_path / manifest_name).write_text(
            json.dumps({"corpus_path": corpus_name}), encoding="utf-8"
        )
        (tmp_path / corpus_name).write_text(
            json.dumps(
                {
                    "key": ["A000001"],
                    "messages": [{"role": "tool", "content": "visible B000001"}],
                }
            )
            + "\n",
            encoding="utf-8",
        )
    targets, visible, hashes = load_training_entity_census(tmp_path)
    assert targets == ("A000001",)
    assert visible == ("A000001", "B000001")
    assert all(not Path(name).is_absolute() for name in hashes)


@pytest.mark.requires_pg
def test_live_phase1_population_builds_portable_draft_evidence(tmp_path):
    from lab.harness import get_connection
    from lab.qualification.source_snapshot import (
        build_phase1_evidence,
        publish_phase1_evidence_root,
        verify_phase1_evidence_root,
    )
    from lab.qualification.store import LocalAuthorityStore
    from lab.qualification.verify_u3 import create_portable_bundle, restore_portable_bundle

    try:
        conn = get_connection()
    except Exception as exc:  # noqa: BLE001 - unavailable integration dependency is a skip
        pytest.skip(f"Postgres unreachable: {exc}")
    try:
        store = LocalAuthorityStore(tmp_path / "cas")
        evidence = build_phase1_evidence(
            conn,
            repo_root=Path.cwd(),
            store=store,
            clerk_cache=Path("lab/runs/clerk_xml_cache"),
        )
        repeated = build_phase1_evidence(
            conn,
            repo_root=Path.cwd(),
            store=store,
            clerk_cache=Path("lab/runs/clerk_xml_cache"),
        )
    finally:
        conn.close()
    assert evidence.source_manifest.row_count == 548367
    assert repeated.manifest_ref == evidence.manifest_ref
    assert repeated.source_manifest == evidence.source_manifest
    answerable_rate = evidence.candidate_ledger.rates["answerable_pair"]
    assert (answerable_rate.total, answerable_rate.accepted, answerable_rate.rejected) == (
        53,
        30,
        0,
    )
    assert (answerable_rate.selected, answerable_rate.unselected) == (30, 23)
    ambiguity_rate = evidence.candidate_ledger.rates["ambiguity_twin"]
    assert (ambiguity_rate.total, ambiguity_rate.accepted, ambiguity_rate.rejected) == (45, 0, 7)
    assert (ambiguity_rate.selected, ambiguity_rate.unselected) == (7, 38)
    assert ambiguity_rate.invalid >= 7
    assert len(evidence.method_audit.items) == 30 and evidence.method_audit.passed
    assert evidence.authoritative_audit.passed_available_checks
    assert evidence.authoritative_audit.qualification_satisfied == (
        evidence.authoritative_audit.passed_available_checks
        and not evidence.authoritative_audit.missing_required_event_ids
        and len(evidence.authoritative_audit.checks)
        >= evidence.authoritative_audit.required_sample_size
    )
    assert evidence.manifest.qualification_state == "draft"
    root_path = tmp_path / "phase1-pairwise2-u3-draft.json"
    publish_phase1_evidence_root(root_path, evidence)
    root, manifest, regenerated = verify_phase1_evidence_root(root_path, store)
    assert root.qualification_state == "draft"
    assert manifest == evidence.manifest
    assert len(regenerated) == 30
    bundle = tmp_path / "portable.zip"
    ambient = store.put_bytes(b"ambient-not-in-root")
    create_portable_bundle(root_path, store, bundle)
    import zipfile

    with zipfile.ZipFile(bundle) as zf:
        assert all(ambient.sha256 not in name for name in zf.namelist())
    restored_store = LocalAuthorityStore(tmp_path / "restored-cas")
    restore_portable_bundle(bundle, restored_store)
    restored = verify_phase1_evidence_root(root_path, restored_store)
    assert restored[1] == manifest and restored[2] == regenerated
