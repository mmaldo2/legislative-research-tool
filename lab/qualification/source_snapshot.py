"""Portable Phase-1 source snapshots and complete pairwise2 candidate ledgers.

The live database is an input to snapshot construction only. Every verifier below operates on
canonical NDJSON bytes and therefore remains usable after database access is removed.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import itertools
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator, model_validator

from lab.experiments.lift_instances import SPLIT_SALT
from lab.experiments.train_split import TRAIN_SPLIT_SALT

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import ArtifactRef, AuthorityModel, ExecutionMode

TASK_ID = "lift.pairwise2_118house"
SNAPSHOT_SCHEMA = "phase1-pairwise2-source/v1"
LEDGER_SCHEMA = "phase1-pairwise2-candidates/v1"
ALLOWED_TABLES = ("bills", "people", "sessions", "vote_events", "vote_records")
REQUIRED_DEPENDENCIES = (
    "ingest_code",
    "migrations",
    "precompute_code",
    "precompute_config",
    "precompute_output",
    "production_gold_query",
    "public_tool_queries",
    "qualification_code",
    "schema",
)
ALLOWED_OPTIONS = frozenset(("yea", "nay", "present", "not_voting"))
TRAINING_MANIFESTS = (
    "corpus_manifest_r4teach0.json",
    "corpus_manifest_r4teach1.json",
    "corpus_manifest_r5dist0.json",
    "corpus_manifest_r5teach0.json",
    "corpus_manifest_r5teach2.json",
    "corpus_manifest_r5teach3.json",
)


class SourceSnapshotError(ValueError):
    pass


class CandidateLedgerError(ValueError):
    pass


def canonical_document_bytes(value: Any) -> bytes:
    if isinstance(value, AuthorityModel):
        value = value.model_dump(mode="json", exclude_none=False)
    return (json.dumps(_json_value(value), indent=2, sort_keys=True) + "\n").encode("utf-8")


class SourceRowRef(AuthorityModel):
    table: str
    identity: str
    row_sha256: str

    @field_validator("row_sha256")
    @classmethod
    def _digest(cls, value: str) -> str:
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError("row_sha256 must be a lowercase SHA-256")
        return value


class SourceClosure(AuthorityModel):
    """Recomputable commitment to an exact, canonically ordered set of source rows."""

    selector: str
    selector_inputs: tuple[str, ...] = ()
    tables: tuple[str, ...]
    row_count: int = Field(ge=0)
    row_refs_sha256: str

    @field_validator("row_refs_sha256")
    @classmethod
    def _closure_digest(cls, value: str) -> str:
        _validate_digest("source closure", value)
        return value


class SourceSection(AuthorityModel):
    table: str
    row_count: int = Field(ge=0)
    sha256: str


class SourceSnapshotManifest(AuthorityModel):
    schema_version: str = SNAPSHOT_SCHEMA
    task_id: str = TASK_ID
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False
    snapshot: ArtifactRef
    uncompressed_sha256: str
    row_count: int = Field(ge=1)
    sections: tuple[SourceSection, ...]
    dependency_digests: tuple[tuple[str, str], ...]

    @model_validator(mode="after")
    def _diagnostic_and_canonical(self) -> SourceSnapshotManifest:
        if self.execution_mode != ExecutionMode.QUALIFICATION_ONLY:
            raise ValueError("source snapshots must remain qualification-only")
        if not self.analysis_only or self.claim_eligible:
            raise ValueError("source snapshots are permanently diagnostic and non-claimable")
        if tuple(sorted(self.sections, key=lambda item: item.table)) != self.sections:
            raise ValueError("source sections must be sorted")
        if tuple(sorted(self.dependency_digests)) != self.dependency_digests:
            raise ValueError("dependency digests must be sorted")
        return self


@dataclass(frozen=True)
class BuiltSourceSnapshot:
    manifest: SourceSnapshotManifest
    payload: bytes


class FrozenSourceSnapshot:
    def __init__(self, manifest: SourceSnapshotManifest, rows: tuple[dict[str, Any], ...]):
        self.manifest = manifest
        self._rows = rows
        self._index = {}
        buckets = {table: [] for table in ALLOWED_TABLES}
        by_person: dict[str, list[dict[str, Any]]] = {}
        by_event: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            self._index[(row["table"], row["identity"])] = row
            buckets[row["table"]].append(row)
            if row["table"] == "vote_records":
                values = row["values"]
                by_person.setdefault(values["person_id"], []).append(row)
                by_event.setdefault(values["vote_event_id"], []).append(row)
        self._tables = {table: tuple(values) for table, values in buckets.items()}
        self._vote_rows_by_person = {
            person_id: tuple(values) for person_id, values in by_person.items()
        }
        self._vote_rows_by_event = {
            event_id: tuple(values) for event_id, values in by_event.items()
        }
        self._refs: dict[tuple[str, str], SourceRowRef] = {}

    def row(self, table: str, identity: str) -> dict[str, Any]:
        try:
            return self._index[(table, identity)]["values"]
        except KeyError as exc:
            raise SourceSnapshotError(f"missing {table} row {identity!r}") from exc

    def ref(self, table: str, identity: str) -> SourceRowRef:
        cached = self._refs.get((table, identity))
        if cached is not None:
            return cached
        row = self._index.get((table, identity))
        if row is None:
            raise SourceSnapshotError(f"missing {table} row {identity!r}")
        ref = SourceRowRef(
            table=table,
            identity=identity,
            row_sha256=sha256_digest(row),
        )
        self._refs[(table, identity)] = ref
        return ref

    def table_rows(self, table: str) -> tuple[dict[str, Any], ...]:
        try:
            return self._tables[table]
        except KeyError as exc:
            raise SourceSnapshotError(f"undeclared source table {table!r}") from exc

    def vote_rows_for_person(self, person_id: str) -> tuple[dict[str, Any], ...]:
        return self._vote_rows_by_person.get(person_id, ())

    def vote_rows_for_event(self, event_id: str) -> tuple[dict[str, Any], ...]:
        return self._vote_rows_by_event.get(event_id, ())


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value


def _select_rows(
    cursor, *, table: str, query: str, columns: tuple[str, ...]
) -> list[dict[str, Any]]:
    cursor.execute(query)
    output = []
    for values in cursor.fetchall():
        row = {name: _json_value(value) for name, value in zip(columns, values, strict=True)}
        identity = (
            f"{row['vote_event_id']}|{row['person_id']}"
            if table == "vote_records"
            else str(row["id"])
        )
        output.append({"table": table, "identity": identity, "values": row})
    return output


def _export_phase1_rows_in_transaction(conn) -> list[dict[str, Any]]:
    """Read the exact pairwise2 source closure in one read-only repeatable-read transaction."""
    cursor = conn.cursor()
    try:
        rows = []
        rows.extend(
            _select_rows(
                cursor,
                table="sessions",
                columns=(
                    "id",
                    "jurisdiction_id",
                    "name",
                    "identifier",
                    "classification",
                    "start_date",
                    "end_date",
                ),
                query=(
                    "SELECT id, jurisdiction_id, name, identifier, classification, start_date, "
                    "end_date FROM sessions WHERE identifier = '118' ORDER BY id"
                ),
            )
        )
        rows.extend(
            _select_rows(
                cursor,
                table="bills",
                columns=(
                    "id",
                    "jurisdiction_id",
                    "session_id",
                    "identifier",
                    "title",
                    "classification",
                    "subject",
                    "status",
                    "status_date",
                    "introduced_date",
                    "openstates_id",
                    "legiscan_id",
                    "congress_bill_id",
                    "govinfo_package_id",
                    "source_urls",
                    "last_ingested_at",
                    "enriched_at",
                ),
                query=(
                    "SELECT b.id, b.jurisdiction_id, b.session_id, b.identifier, b.title, "
                    "b.classification, b.subject, b.status, b.status_date, b.introduced_date, "
                    "b.openstates_id, b.legiscan_id, b.congress_bill_id, b.govinfo_package_id, "
                    "b.source_urls, b.last_ingested_at, b.enriched_at FROM bills b JOIN sessions s "
                    "ON s.id = b.session_id WHERE s.identifier = '118' ORDER BY b.id"
                ),
            )
        )
        rows.extend(
            _select_rows(
                cursor,
                table="vote_events",
                columns=(
                    "id",
                    "bill_id",
                    "vote_date",
                    "chamber",
                    "motion_text",
                    "result",
                    "yes_count",
                    "no_count",
                    "other_count",
                ),
                query=(
                    "SELECT ve.id, ve.bill_id, ve.vote_date, ve.chamber, ve.motion_text, "
                    "ve.result, "
                    "ve.yes_count, ve.no_count, ve.other_count FROM vote_events ve JOIN bills b "
                    "ON b.id = ve.bill_id JOIN sessions s ON s.id = b.session_id WHERE "
                    "s.identifier = '118' AND ve.chamber = 'house' ORDER BY ve.id"
                ),
            )
        )
        rows.extend(
            _select_rows(
                cursor,
                table="vote_records",
                columns=("id", "vote_event_id", "person_id", "option"),
                query=(
                    "SELECT vr.id, vr.vote_event_id, vr.person_id, vr.option FROM vote_records vr "
                    "JOIN vote_events ve ON ve.id = vr.vote_event_id JOIN bills b ON b.id = "
                    "ve.bill_id JOIN sessions s ON s.id = b.session_id WHERE s.identifier = '118' "
                    "AND ve.chamber = 'house' ORDER BY vr.vote_event_id, vr.person_id"
                ),
            )
        )
        rows.extend(
            _select_rows(
                cursor,
                table="people",
                columns=(
                    "id",
                    "name",
                    "sort_name",
                    "party",
                    "current_jurisdiction_id",
                    "current_chamber",
                    "current_district",
                    "image_url",
                    "openstates_id",
                    "bioguide_id",
                    "legiscan_id",
                ),
                query=(
                    "SELECT id, name, sort_name, party, current_jurisdiction_id, current_chamber, "
                    "current_district, image_url, openstates_id, bioguide_id, legiscan_id FROM "
                    "people ORDER BY id"
                ),
            )
        )
        return rows
    finally:
        cursor.close()


def phase1_schema_material(conn) -> dict[str, Any]:
    """Capture the live column and constraint contract; migrations alone are not authority."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT table_name, column_name, ordinal_position, data_type, udt_name, is_nullable, "
            "column_default FROM information_schema.columns WHERE table_schema = 'public' AND "
            "table_name IN ('people','sessions','bills','vote_events','vote_records') "
            "ORDER BY table_name, ordinal_position"
        )
        columns = [
            {
                "table": table,
                "column": column,
                "ordinal": ordinal,
                "data_type": data_type,
                "udt_name": udt_name,
                "nullable": nullable,
                "default": default,
            }
            for table, column, ordinal, data_type, udt_name, nullable, default in cursor.fetchall()
        ]
        cursor.execute(
            "SELECT c.relname, con.conname, con.contype, pg_get_constraintdef(con.oid, true) "
            "FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname IN "
            "('people','sessions','bills','vote_events','vote_records') "
            "ORDER BY c.relname, con.conname"
        )
        constraints = [
            {"table": table, "name": name, "type": kind, "definition": definition}
            for table, name, kind, definition in cursor.fetchall()
        ]
        cursor.execute("SELECT version_num FROM alembic_version ORDER BY version_num")
        alembic = [row[0] for row in cursor.fetchall()]
        return {"columns": columns, "constraints": constraints, "alembic_versions": alembic}
    finally:
        cursor.close()


def validate_phase1_schema_material(material: dict[str, Any]) -> None:
    columns = {(row["table"], row["column"]) for row in material.get("columns", [])}
    required_columns = {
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
    }
    missing = sorted(required_columns - columns)
    if missing:
        raise SourceSnapshotError(f"live schema lacks required columns {missing}")
    definitions = tuple(
        (row["table"], str(row["definition"]).casefold()) for row in material.get("constraints", [])
    )
    if not any(
        table == "vote_records" and "unique (vote_event_id, person_id)" in definition
        for table, definition in definitions
    ):
        raise SourceSnapshotError("live schema lacks the vote_records semantic unique constraint")
    for table, reference in (
        ("bills", "sessions"),
        ("vote_events", "bills"),
        ("vote_records", "vote_events"),
        ("vote_records", "people"),
    ):
        if not any(
            candidate == table
            and definition.startswith("foreign key")
            and f"references {reference}" in definition
            for candidate, definition in definitions
        ):
            raise SourceSnapshotError(
                f"live schema lacks required {table} -> {reference} foreign key"
            )


def _tree_digest(root: Path, paths: tuple[str, ...]) -> str:
    return sha256_digest(
        {
            path: sha256_bytes((root / path).read_bytes().replace(b"\r\n", b"\n"))
            for path in sorted(paths)
        }
    )


_DEPENDENCY_CONTRACT = {
    "files": ("lab/experiments/lift_instances.py", "src/api/chat.py"),
    "tables": ("bills", "people", "sessions", "vote_events", "vote_records"),
    "orm_models": ("Bill", "LegislativeSession", "Person", "VoteEvent", "VoteRecord"),
    "gold_literals": ("118", "house", "nay", "yea"),
    "services": (),
}


def validate_phase1_dependency_contract(
    *, gold_source: str, tool_source: str, declared: dict[str, tuple[str, ...]] | None = None
) -> dict[str, tuple[str, ...]]:
    """Mechanically reject executable dependency kinds outside the frozen U3 contract."""
    contract = declared or _DEPENDENCY_CONTRACT
    sql_tables = set(re.findall(r"(?i)\b(?:FROM|JOIN)\s+([a-z_]+)", gold_source))
    model_map = {
        "Bill": "bills",
        "LegislativeSession": "sessions",
        "Person": "people",
        "VoteEvent": "vote_events",
        "VoteRecord": "vote_records",
    }
    models = {name for name in model_map if re.search(rf"\b{name}\b", tool_source)}
    observed_tables = sql_tables | {model_map[name] for name in models}
    undeclared_tables = observed_tables - set(contract["tables"])
    undeclared_models = models - set(contract["orm_models"])
    if undeclared_tables or undeclared_models:
        raise SourceSnapshotError(
            f"undeclared dependency table/model: {sorted(undeclared_tables | undeclared_models)}"
        )
    combined = gold_source + "\n" + tool_source
    file_calls = set(
        re.findall(r"\b(?:open|read_text|read_bytes|write_text|write_bytes)\s*\(", combined)
    )
    if file_calls:
        raise SourceSnapshotError(f"undeclared dependency file access: {sorted(file_calls)}")
    services = set(re.findall(r"\b(requests|httpx|boto3|urlopen|aiohttp|socket)\b", combined))
    if services - set(contract["services"]):
        raise SourceSnapshotError(f"undeclared dependency service: {sorted(services)}")
    required_literals = set(contract["gold_literals"])
    tree = ast.parse(gold_source)
    string_constants = "\n".join(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )
    observed_literals = set(re.findall(r"'([A-Za-z0-9_]+)'", string_constants))
    observed_literals.update(
        match.group(1)
        for match in re.finditer(r"(?:CONGRESS|CHAMBER)\s*=\s*['\"]([^'\"]+)['\"]", gold_source)
    )
    missing_literals = required_literals - observed_literals
    undeclared_literals = observed_literals - required_literals
    if missing_literals:
        raise SourceSnapshotError(
            f"declared gold literal missing from code: {sorted(missing_literals)}"
        )
    if undeclared_literals:
        raise SourceSnapshotError(f"undeclared gold literal: {sorted(undeclared_literals)}")
    return {
        "tables": tuple(sorted(observed_tables)),
        "orm_models": tuple(sorted(models)),
        "files": tuple(contract["files"]),
        "literals": tuple(sorted(required_literals)),
        "services": tuple(sorted(services)),
    }


def phase1_dependency_digests(
    *, repo_root: Path, schema_material: Any, precompute_output: Any
) -> dict[str, str]:
    """Bind the complete declared source/gold/tool implementation inventory."""
    from lab.experiments import lift_instances
    from src.api import chat

    gold_path = repo_root / "lab/experiments/lift_instances.py"
    tool_path = repo_root / "src/api/chat.py"
    gold_bytes = gold_path.read_bytes().replace(b"\r\n", b"\n")
    tool_bytes = tool_path.read_bytes().replace(b"\r\n", b"\n")
    dependency_contract = validate_phase1_dependency_contract(
        gold_source="\n".join(
            (
                inspect.getsource(lift_instances._pairwise_gold),
                f"CONGRESS = {lift_instances.CONGRESS!r}",
                f"CHAMBER = {lift_instances.CHAMBER!r}",
            )
        ),
        tool_source="\n".join(
            (
                inspect.getsource(chat._tool_find_people),
                inspect.getsource(chat._encode_position_records),
                inspect.getsource(chat._tool_get_member_vote_positions),
            )
        ),
    )
    return {
        "schema": sha256_digest(schema_material),
        "migrations": _tree_digest(
            repo_root,
            tuple(
                path.relative_to(repo_root).as_posix()
                for path in (repo_root / "migrations").rglob("*")
                if path.is_file()
            ),
        ),
        "ingest_code": _tree_digest(
            repo_root,
            (
                "src/ingestion/normalizer.py",
                "src/ingestion/vote_parsers.py",
                "src/ingestion/votes.py",
            ),
        ),
        "production_gold_query": sha256_digest(
            {
                "module_sha256": sha256_bytes(gold_bytes),
                "congress": lift_instances.CONGRESS,
                "chamber": lift_instances.CHAMBER,
                "contract": dependency_contract,
            }
        ),
        "public_tool_queries": sha256_digest(
            {
                "module_sha256": sha256_bytes(tool_bytes),
                "contract": dependency_contract,
            }
        ),
        "qualification_code": _tree_digest(
            repo_root,
            (
                "lab/experiments/round6_twin_intake.py",
                "lab/qualification/build_u3.py",
                "lab/qualification/gold_audit.py",
                "lab/qualification/side_effect_inventory.py",
                "lab/qualification/source_snapshot.py",
                "lab/qualification/store.py",
                "lab/qualification/verify_u3.py",
            ),
        ),
        "precompute_code": _tree_digest(repo_root, ("lab/precompute.py",)),
        "precompute_config": sha256_digest(
            {
                "congress": "118",
                "chamber": "house",
                "options": sorted(ALLOWED_OPTIONS),
                "split_salt": SPLIT_SALT,
                "train_split_salt": TRAIN_SPLIT_SALT,
            }
        ),
        "precompute_output": sha256_digest(precompute_output),
    }


def phase1_window_health(rows: list[dict[str, Any]]) -> dict[str, Any]:
    normalized = _normalize_rows(rows)
    _validate_relations(normalized)
    events = {row["identity"]: row["values"] for row in normalized if row["table"] == "vote_events"}
    sessions = [
        row["values"]
        for row in normalized
        if row["table"] == "sessions" and row["values"]["identifier"] == "118"
    ]
    if sessions[0].get("jurisdiction_id") != "us":
        raise SourceSnapshotError("Congress 118 session is not federal jurisdiction us")
    bills = {row["identity"]: row["values"] for row in normalized if row["table"] == "bills"}
    for event_id, event in events.items():
        match = re.fullmatch(r"us-house-118-(2023|2024)-(\d{4})", event_id)
        if match is None:
            raise SourceSnapshotError(f"vote event {event_id!r} has an invalid Phase-1 identity")
        if not str(event.get("vote_date", "")).startswith(match.group(1)):
            raise SourceSnapshotError(f"vote event {event_id!r} disagrees with its vote date")
        bill = bills[event["bill_id"]]
        if bill.get("session_id") != sessions[0]["id"] or bill.get("jurisdiction_id") != "us":
            raise SourceSnapshotError(f"vote event {event_id!r} escaped its federal session")
    by_event = {event_id: {option: 0 for option in ALLOWED_OPTIONS} for event_id in events}
    for source_row in normalized:
        if source_row["table"] == "vote_records":
            record = source_row["values"]
            by_event[record["vote_event_id"]][record["option"]] += 1
    mismatches = []
    for event_id, event in events.items():
        counts = by_event[event_id]
        actual = (counts["yea"], counts["nay"], counts["present"] + counts["not_voting"])
        official = (event["yes_count"], event["no_count"], event["other_count"])
        if actual != official:
            mismatches.append((event_id, actual, official))
    if mismatches:
        raise SourceSnapshotError(f"window reconciliation failed for {len(mismatches)} events")
    return {
        "event_count": len(events),
        "record_count": sum(len(counts) and sum(counts.values()) for counts in by_event.values()),
        "member_count": len(
            {row["values"]["person_id"] for row in normalized if row["table"] == "vote_records"}
        ),
        "reconciliation_mismatches": 0,
    }


def training_entity_census_from_payloads(
    payloads: dict[str, bytes],
) -> tuple[tuple[str, ...], tuple[str, ...], dict[str, str]]:
    """Derive target and visible entities from a filename-addressed frozen corpus closure."""
    member_pattern = re.compile(rb"\b[A-Z]\d{6}\b")
    members: set[str] = set()
    visible_members: set[str] = set()
    hashes: dict[str, str] = {}
    corpus_names: set[str] = set()
    for name in TRAINING_MANIFESTS:
        try:
            manifest_bytes = payloads[name]
        except KeyError as exc:
            raise CandidateLedgerError(f"missing frozen training manifest {name}") from exc
        hashes[name] = sha256_bytes(manifest_bytes)
        manifest = json.loads(manifest_bytes)
        corpus_name = manifest["corpus_path"]
        if corpus_name in corpus_names:
            raise CandidateLedgerError(f"duplicate corpus path {corpus_name}")
        corpus_names.add(corpus_name)
        try:
            corpus_bytes = payloads[corpus_name]
        except KeyError as exc:
            raise CandidateLedgerError(f"missing frozen training corpus {corpus_name}") from exc
        hashes[corpus_name] = sha256_bytes(corpus_bytes)
        visible_members.update(
            match.decode("ascii") for match in member_pattern.findall(corpus_bytes)
        )
        for raw_line in corpus_bytes.splitlines():
            row = json.loads(raw_line)
            key = row.get("key")
            if not isinstance(key, list) or not key or not isinstance(key[0], str):
                raise CandidateLedgerError(f"malformed semantic corpus key in {corpus_name}")
            key_bytes = key[0].encode("utf-8")
            members.update(match.decode("ascii") for match in member_pattern.findall(key_bytes))
    return (
        tuple(sorted(members)),
        tuple(sorted(visible_members)),
        dict(sorted(hashes.items())),
    )


def load_training_entity_census(
    runs_dir: Path,
) -> tuple[tuple[str, ...], tuple[str, ...], dict[str, str]]:
    payloads: dict[str, bytes] = {}
    for name in TRAINING_MANIFESTS:
        manifest_path = runs_dir / name
        if not manifest_path.is_file():
            raise CandidateLedgerError(f"missing frozen training manifest {manifest_path}")
        payloads[name] = manifest_path.read_bytes()
        corpus_name = json.loads(payloads[name])["corpus_path"]
        corpus_path = runs_dir / corpus_name
        if not corpus_path.is_file():
            raise CandidateLedgerError(f"missing frozen training corpus {corpus_path}")
        payloads[corpus_name] = corpus_path.read_bytes()
    return training_entity_census_from_payloads(payloads)


def _validate_digest(name: str, value: str) -> None:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise SourceSnapshotError(f"dependency {name!r} is not a full lowercase SHA-256")


def _normalize_rows(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw in rows:
        if set(raw) != {"table", "identity", "values"}:
            raise SourceSnapshotError("source rows require exactly table, identity, and values")
        table, identity, values = raw["table"], raw["identity"], raw["values"]
        if table not in ALLOWED_TABLES:
            raise SourceSnapshotError(f"undeclared source table {table!r}")
        if not isinstance(identity, str) or not identity:
            raise SourceSnapshotError("source row identity must be a nonempty string")
        if not isinstance(values, dict):
            raise SourceSnapshotError("source row values must be a mapping")
        key = (table, identity)
        if key in seen:
            raise SourceSnapshotError(f"duplicate source row {table}/{identity}")
        seen.add(key)
        expected = (
            f"{values.get('vote_event_id')}|{values.get('person_id')}"
            if table == "vote_records"
            else values.get("id")
        )
        if expected != identity:
            raise SourceSnapshotError(
                f"source row identity {identity!r} disagrees with {table} natural key {expected!r}"
            )
        normalized.append({"table": table, "identity": identity, "values": values})
    return tuple(sorted(normalized, key=lambda row: (row["table"], row["identity"])))


def _validate_relations(rows: tuple[dict[str, Any], ...]) -> None:
    by_table = {
        table: {row["identity"]: row["values"] for row in rows if row["table"] == table}
        for table in ALLOWED_TABLES
    }
    sessions_118 = [row for row in by_table["sessions"].values() if row.get("identifier") == "118"]
    if len(sessions_118) != 1:
        raise SourceSnapshotError("source must contain exactly one Congress 118 session row")
    for bill in by_table["bills"].values():
        if bill.get("session_id") not in by_table["sessions"]:
            raise SourceSnapshotError(f"bill {bill.get('id')!r} has missing sessions row")
    for event in by_table["vote_events"].values():
        if event.get("bill_id") not in by_table["bills"]:
            raise SourceSnapshotError(f"vote event {event.get('id')!r} has missing bills row")
        if event.get("chamber") != "house":
            raise SourceSnapshotError(f"vote event {event.get('id')!r} escaped the House window")
    for record in by_table["vote_records"].values():
        if record.get("vote_event_id") not in by_table["vote_events"]:
            raise SourceSnapshotError(
                f"vote record {record.get('id')!r} has missing vote_events row"
            )
        if record.get("person_id") not in by_table["people"]:
            raise SourceSnapshotError(f"vote record {record.get('id')!r} has missing people row")
        if record.get("option") not in ALLOWED_OPTIONS:
            raise SourceSnapshotError(
                f"vote record {record.get('id')!r} has invalid option {record.get('option')!r}"
            )


def build_source_snapshot(
    rows: list[dict[str, Any]], *, dependency_digests: dict[str, str]
) -> BuiltSourceSnapshot:
    keys = tuple(sorted(dependency_digests))
    missing = sorted(set(REQUIRED_DEPENDENCIES) - set(keys))
    extra = sorted(set(keys) - set(REQUIRED_DEPENDENCIES))
    if missing:
        raise SourceSnapshotError(f"dependency inventory missing {missing}")
    if extra:
        raise SourceSnapshotError(f"undeclared dependency inputs {extra}")
    for name, digest in dependency_digests.items():
        _validate_digest(name, digest)

    normalized = _normalize_rows(rows)
    _validate_relations(normalized)
    payload = bytearray()
    section_hashers = {table: hashlib.sha256() for table in ALLOWED_TABLES}
    section_counts = {table: 0 for table in ALLOWED_TABLES}
    for row in normalized:
        line = canonical_json_bytes(row) + b"\n"
        payload.extend(line)
        section_hashers[row["table"]].update(line)
        section_counts[row["table"]] += 1
    raw_payload = bytes(payload)
    # Canonical JSONL is the authority.  Compression libraries are not: gzip output varies
    # across supported Python/zlib platforms (including its OS header byte).
    snapshot_digest = sha256_bytes(raw_payload)
    sections = tuple(
        SourceSection(
            table=table,
            row_count=section_counts[table],
            sha256=section_hashers[table].hexdigest(),
        )
        for table in ALLOWED_TABLES
    )
    manifest = SourceSnapshotManifest(
        snapshot=ArtifactRef(
            uri=f"cas://sha256/{snapshot_digest}",
            sha256=snapshot_digest,
            size_bytes=len(raw_payload),
            media_type="application/x-ndjson",
        ),
        uncompressed_sha256=snapshot_digest,
        row_count=len(normalized),
        sections=sections,
        dependency_digests=tuple(sorted(dependency_digests.items())),
    )
    return BuiltSourceSnapshot(manifest=manifest, payload=raw_payload)


def load_source_snapshot(manifest: SourceSnapshotManifest, payload: bytes) -> FrozenSourceSnapshot:
    if sha256_bytes(payload) != manifest.snapshot.sha256:
        raise SourceSnapshotError("source snapshot payload digest mismatch")
    if manifest.snapshot.size_bytes != len(payload):
        raise SourceSnapshotError("source snapshot payload size mismatch")
    raw = payload
    if manifest.snapshot.media_type != "application/x-ndjson":
        raise SourceSnapshotError("source snapshot media type is not canonical JSONL")
    if sha256_bytes(raw) != manifest.uncompressed_sha256:
        raise SourceSnapshotError("source snapshot canonical digest mismatch")
    parsed: list[dict[str, Any]] = []
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            raise SourceSnapshotError("source snapshot row lacks terminal newline")
        value = json.loads(line)
        if canonical_json_bytes(value) + b"\n" != line:
            raise SourceSnapshotError("source snapshot contains noncanonical row bytes")
        parsed.append(value)
    rebuilt = build_source_snapshot(parsed, dependency_digests=dict(manifest.dependency_digests))
    if rebuilt.manifest != manifest or rebuilt.payload != payload:
        raise SourceSnapshotError("source snapshot manifest does not describe its exact rows")
    return FrozenSourceSnapshot(manifest, tuple(parsed))


class CandidateDisposition(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NOT_SELECTED = "not_selected"


class PairwiseTaskContract(AuthorityModel):
    intended_construct: str
    authentic_workflow: str
    authoritative_interpretation: str
    question_to_gold: str
    answerability_and_uniqueness: str
    legitimate_empty_answer: str
    refusal_conditions: tuple[str, ...]
    accepted_answer_shape: str
    boundary_classes: tuple[str, ...]
    known_shortcuts: tuple[str, ...]
    shortcut_evidence_status: str
    permitted_conclusions: tuple[str, ...]
    prohibited_conclusions: tuple[str, ...]
    known_limitations: tuple[str, ...]


class PredicateProvenance(AuthorityModel):
    predicate: str
    authority: str
    governing_artifact: str
    committed_before_first_data: bool


class AuthoritativeSampleStratum(AuthorityModel):
    source: str
    congress: str
    chamber: str
    year: int
    allocation: int = Field(ge=1)


class Phase1PairwiseSpec(AuthorityModel):
    schema_version: str = "phase1-pairwise2-spec/v1"
    task_id: str = TASK_ID
    task_contract: PairwiseTaskContract
    seed: int
    n_answerable: int = Field(ge=1)
    n_ambiguity_twins: int = Field(ge=0)
    split: str
    train_split: str
    twin_design: str
    ambiguous_queries: tuple[str, ...]
    training_member_ids: tuple[str, ...]
    training_manifests: tuple[str, ...] = TRAINING_MANIFESTS
    apply_repository_splits: bool = False
    minimum_ambiguity_matches: int = Field(default=1, ge=1)
    require_distinct_ambiguity_gold: bool = False
    require_semantic_ambiguity: bool = False
    authoritative_sample_seed: int = 4630
    authoritative_sample_size: int = Field(default=59, ge=1)
    authoritative_sample_strata: tuple[AuthoritativeSampleStratum, ...] = (
        AuthoritativeSampleStratum(
            source="house-clerk", congress="118", chamber="house", year=2023, allocation=30
        ),
        AuthoritativeSampleStratum(
            source="house-clerk", congress="118", chamber="house", year=2024, allocation=29
        ),
    )
    tolerated_source_error_rate: float = Field(default=0.05, gt=0.0, lt=1.0)
    semantic_authority_status: str = "unresolved"
    zero_shared_policy: str = "answer_zero"
    construction_procedure: str = "sha256-order-adjacent-disjoint/v1"
    rejection_rules: tuple[str, ...] = (
        "answerable_names_resolve_uniquely",
        "ambiguity_match_sets_do_not_overlap",
        "no_training_entity_overlap",
        "no_silent_top_up",
    )
    predicate_provenance: tuple[PredicateProvenance, ...] = ()
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False

    @model_validator(mode="after")
    def _canonical_spec(self) -> Phase1PairwiseSpec:
        if len(set(self.ambiguous_queries)) != len(self.ambiguous_queries):
            raise CandidateLedgerError("ambiguous queries must be unique")
        if tuple(sorted(set(self.training_member_ids))) != self.training_member_ids:
            raise CandidateLedgerError("training member ids must be sorted and unique")
        if self.training_manifests != TRAINING_MANIFESTS:
            raise CandidateLedgerError("training manifest universe differs from the frozen closure")
        if self.execution_mode != ExecutionMode.QUALIFICATION_ONLY or self.claim_eligible:
            raise CandidateLedgerError("candidate qualification is diagnostic and non-claimable")
        if self.zero_shared_policy not in ("answer_zero", "refuse"):
            raise CandidateLedgerError(
                "zero_shared_policy must explicitly be answer_zero or refuse"
            )
        if (
            sum(item.allocation for item in self.authoritative_sample_strata)
            != self.authoritative_sample_size
        ):
            raise CandidateLedgerError("authoritative sample strata do not sum to sample size")
        keys = tuple(
            (item.source, item.congress, item.chamber, item.year)
            for item in self.authoritative_sample_strata
        )
        if tuple(sorted(keys)) != keys or len(set(keys)) != len(keys):
            raise CandidateLedgerError("authoritative sample strata must be canonical")
        return self


class CandidateEntry(AuthorityModel):
    candidate_id: str
    construction_class: str
    rank: int = Field(ge=0)
    entity_tuple: tuple[str, ...]
    disposition: CandidateDisposition
    selected: bool
    valid: bool
    rejection_reasons: tuple[str, ...]
    resolved_members: tuple[tuple[str, ...], ...] = ()
    semantic_members: tuple[tuple[str, ...], ...] = ()
    source_rows: tuple[SourceRowRef, ...]
    determining_closure: SourceClosure
    resolution_universe_sha256: str


class CandidateRate(AuthorityModel):
    total: int = Field(ge=0)
    accepted: int = Field(ge=0)
    rejected: int = Field(ge=0)
    not_selected: int = Field(ge=0)
    selected: int = Field(ge=0)
    unselected: int = Field(ge=0)
    valid: int = Field(ge=0)
    invalid: int = Field(ge=0)


class CandidateLedger(AuthorityModel):
    schema_version: str = LEDGER_SCHEMA
    task_id: str = TASK_ID
    source_snapshot_sha256: str
    source_manifest_sha256: str
    spec_sha256: str
    construction_universe_closure: SourceClosure
    candidates: tuple[CandidateEntry, ...]
    rates: dict[str, CandidateRate]
    accepted_count: int = Field(ge=0)
    ledger_sha256: str
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False

    @model_validator(mode="after")
    def _verify_ledger(self) -> CandidateLedger:
        candidate_ids = [item.candidate_id for item in self.candidates]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("candidate ledger contains duplicate stable identities")
        classes = {item.construction_class for item in self.candidates}
        expected_classes = {"answerable_pair", "ambiguity_twin"}
        if classes != expected_classes or set(self.rates) != expected_classes:
            raise ValueError("candidate ledger construction classes/rates are not exact")
        for construction_class, rate in self.rates.items():
            group = [
                item for item in self.candidates if item.construction_class == construction_class
            ]
            if sorted(item.rank for item in group) != list(range(len(group))):
                raise ValueError(f"{construction_class} candidate ranks are not contiguous")
            actual = CandidateRate(
                total=len(group),
                accepted=sum(item.disposition == CandidateDisposition.ACCEPTED for item in group),
                rejected=sum(item.disposition == CandidateDisposition.REJECTED for item in group),
                not_selected=sum(
                    item.disposition == CandidateDisposition.NOT_SELECTED for item in group
                ),
                selected=sum(item.selected for item in group),
                unselected=sum(not item.selected for item in group),
                valid=sum(item.valid for item in group),
                invalid=sum(not item.valid for item in group),
            )
            if rate != actual:
                raise ValueError(f"{construction_class} candidate rates disagree with rows")
        if self.accepted_count != sum(
            item.disposition == CandidateDisposition.ACCEPTED for item in self.candidates
        ):
            raise ValueError("candidate accepted_count disagrees with rows")
        payload = self.model_dump(mode="json", exclude={"ledger_sha256"})
        if self.ledger_sha256 != sha256_digest(payload):
            raise ValueError("candidate ledger self-digest mismatch")
        if self.execution_mode != ExecutionMode.QUALIFICATION_ONLY or self.claim_eligible:
            raise ValueError("candidate ledger escaped diagnostic isolation")
        return self


class NamedArtifactRef(AuthorityModel):
    name: str
    artifact: ArtifactRef


class Phase1EvidenceManifest(AuthorityModel):
    schema_version: str = "phase1-pairwise2-evidence/v1"
    task_id: str = TASK_ID
    source_snapshot: ArtifactRef
    source_manifest: ArtifactRef
    base_spec: ArtifactRef
    effective_spec: ArtifactRef
    candidate_ledger: ArtifactRef
    regenerated_items: ArtifactRef
    method_audit: ArtifactRef
    boundary_audit: ArtifactRef
    authoritative_source_audit: ArtifactRef
    dependency_inventory: ArtifactRef
    training_inputs: tuple[NamedArtifactRef, ...]
    historical_intake: tuple[ArtifactRef, ...]
    qualification_state: str = "draft"
    blockers: tuple[str, ...]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False

    @model_validator(mode="after")
    def _permanently_diagnostic(self) -> Phase1EvidenceManifest:
        if self.qualification_state != "draft":
            raise ValueError("U3 evidence cannot promote the Phase-1 candidate")
        if self.execution_mode != ExecutionMode.QUALIFICATION_ONLY or self.claim_eligible:
            raise ValueError("U3 evidence must remain diagnostic and non-claimable")
        if not self.blockers:
            raise ValueError("U3 evidence must state why independent qualification is incomplete")
        return self


class Phase1EvidenceRoot(AuthorityModel):
    schema_version: str = "phase1-pairwise2-evidence-root/v1"
    task_id: str = TASK_ID
    evidence_manifest: ArtifactRef
    qualification_state: str = "draft"
    blockers: tuple[str, ...]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False

    @model_validator(mode="after")
    def _draft_only(self) -> Phase1EvidenceRoot:
        if self.qualification_state != "draft" or self.claim_eligible:
            raise ValueError("U3 evidence root must remain DRAFT and non-claimable")
        if not self.blockers:
            raise ValueError("U3 evidence root must preserve explicit blockers")
        return self


@dataclass(frozen=True)
class BuiltPhase1Evidence:
    manifest: Phase1EvidenceManifest
    manifest_ref: ArtifactRef
    source_manifest: SourceSnapshotManifest
    candidate_ledger: CandidateLedger
    method_audit: Any
    boundary_audit: Any
    authoritative_audit: Any


def publish_phase1_evidence_root(path: Path, evidence: BuiltPhase1Evidence) -> Phase1EvidenceRoot:
    from .store import atomic_write

    root = Phase1EvidenceRoot(
        evidence_manifest=evidence.manifest_ref,
        blockers=evidence.manifest.blockers,
    )
    atomic_write(path, canonical_document_bytes(root))
    return root


def _load_authority_model(store, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise SourceSnapshotError(f"noncanonical {model_type.__name__} authority bytes")
    return model


def verify_phase1_evidence_root(
    root_path: Path, store
) -> tuple[Phase1EvidenceRoot, Phase1EvidenceManifest, tuple[dict[str, Any], ...]]:
    """Resolve and replay the adopted DRAFT closure using CAS bytes only; no database access."""
    root_payload = root_path.read_bytes()
    root = Phase1EvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise SourceSnapshotError("noncanonical Phase-1 evidence root")
    manifest = _load_authority_model(store, root.evidence_manifest, Phase1EvidenceManifest)
    if root.blockers != manifest.blockers:
        raise SourceSnapshotError("evidence root blockers disagree with manifest")
    source_manifest = _load_authority_model(store, manifest.source_manifest, SourceSnapshotManifest)
    source_payload = store.get_bytes(manifest.source_snapshot)
    if source_manifest.snapshot != manifest.source_snapshot:
        raise SourceSnapshotError("evidence source manifest/payload identity mismatch")
    snapshot = load_source_snapshot(source_manifest, source_payload)
    base_spec = _load_authority_model(store, manifest.base_spec, Phase1PairwiseSpec)
    spec = _load_authority_model(store, manifest.effective_spec, Phase1PairwiseSpec)
    if base_spec.model_copy(update={"training_member_ids": spec.training_member_ids}) != spec:
        raise SourceSnapshotError(
            "effective specification differs from base beyond derived training entities"
        )
    ledger = _load_authority_model(store, manifest.candidate_ledger, CandidateLedger)
    if ledger.spec_sha256 != sha256_digest(spec):
        raise SourceSnapshotError("evidence ledger/spec binding mismatch")
    if ledger.source_snapshot_sha256 != source_manifest.snapshot.sha256:
        raise SourceSnapshotError("evidence ledger/source binding mismatch")
    rebuilt_ledger = build_candidate_ledger(snapshot, spec)
    if rebuilt_ledger != ledger:
        raise SourceSnapshotError(
            "offline candidate ledger regeneration differs from adopted bytes"
        )
    regenerated = regenerate_pairwise2_items(snapshot, ledger, spec)
    if store.get_bytes(manifest.regenerated_items) != canonical_document_bytes(regenerated):
        raise SourceSnapshotError("offline regenerated items differ from adopted bytes")
    from .gold_audit import (
        AuthoritativeSourceAudit,
        BoundaryAuditReport,
        PairwiseMethodAudit,
        audit_authoritative_xml_sample,
        audit_pairwise_boundaries,
        audit_pairwise_methods,
    )

    method = _load_authority_model(store, manifest.method_audit, PairwiseMethodAudit)
    expected_pairs = {
        entry.candidate_id: entry.entity_tuple
        for entry in ledger.candidates
        if entry.construction_class == "answerable_pair"
        and entry.disposition == CandidateDisposition.ACCEPTED
    }
    method_pairs = {item.candidate_id: item.pair for item in method.items}
    if method_pairs != expected_pairs:
        raise SourceSnapshotError("method audit population differs from accepted ledger")
    if len(manifest.historical_intake) < 2:
        raise SourceSnapshotError("historical intake closure lacks frozen pairwise rows")
    historical_rows = _historical_pairwise_rows_bytes(
        store.get_bytes(manifest.historical_intake[1])
    )
    historical_gold_by_candidate = {
        candidate_id: historical_rows[pair]["gold"] for candidate_id, pair in expected_pairs.items()
    }
    if {
        item.candidate_id: item.historical_persisted.model_dump(mode="python")
        for item in method.items
    } != historical_gold_by_candidate:
        raise SourceSnapshotError("method audit historical gold differs from frozen intake rows")
    expected_method = audit_pairwise_methods(
        snapshot,
        pairs=expected_pairs,
        production_gold={
            item.candidate_id: item.production.model_dump(mode="python") for item in method.items
        },
        historical_gold=historical_gold_by_candidate,
    )
    if expected_method != method:
        raise SourceSnapshotError("offline method audit replay differs from adopted bytes")
    boundary = _load_authority_model(store, manifest.boundary_audit, BoundaryAuditReport)
    if audit_pairwise_boundaries(snapshot, ledger) != boundary:
        raise SourceSnapshotError("offline boundary audit replay differs from adopted bytes")
    authoritative = _load_authority_model(
        store, manifest.authoritative_source_audit, AuthoritativeSourceAudit
    )
    artifacts = {ref.sha256: ref for ref in authoritative.raw_artifacts}
    xml_by_event = {
        check.event_id: store.get_bytes(artifacts[check.raw_sha256])
        for check in authoritative.checks
    }
    expected_authoritative = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event=xml_by_event,
        sample_seed=spec.authoritative_sample_seed,
        required_sample_size=spec.authoritative_sample_size,
        sample_strata=spec.authoritative_sample_strata,
    )
    if expected_authoritative != authoritative:
        raise SourceSnapshotError("offline authoritative audit replay differs from adopted bytes")
    dependency_payload = store.get_bytes(manifest.dependency_inventory)
    dependency_inventory = json.loads(dependency_payload)
    if dependency_payload != canonical_document_bytes(dependency_inventory):
        raise SourceSnapshotError("noncanonical dependency inventory")
    if dependency_inventory.get("dependency_digests") != dict(source_manifest.dependency_digests):
        raise SourceSnapshotError("dependency inventory disagrees with source manifest")
    if (
        sha256_digest(dependency_inventory.get("precompute_output"))
        != dict(source_manifest.dependency_digests)["precompute_output"]
    ):
        raise SourceSnapshotError("precompute output digest mismatch")
    if (
        tuple(dependency_inventory.get("training_target_member_ids", ()))
        != spec.training_member_ids
    ):
        raise SourceSnapshotError("training target census disagrees with effective specification")
    training_payloads = {
        item.name: store.get_bytes(item.artifact) for item in manifest.training_inputs
    }
    targets, visible, training_hashes = training_entity_census_from_payloads(training_payloads)
    if targets != spec.training_member_ids:
        raise SourceSnapshotError("portable training target census mismatch")
    if training_hashes != dependency_inventory.get("training_input_sha256"):
        raise SourceSnapshotError("portable training input hashes mismatch")
    if len(visible) != dependency_inventory.get("model_visible_member_count"):
        raise SourceSnapshotError("portable model-visible census mismatch")
    for ref in manifest.historical_intake:
        store.get_bytes(ref)
    return root, manifest, regenerated


def load_phase1_spec(path: Path) -> tuple[Phase1PairwiseSpec, bytes]:
    payload = path.read_bytes()
    try:
        value = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise CandidateLedgerError(f"invalid Phase-1 specification: {exc}") from exc
    expected = canonical_document_bytes(value)
    if payload != expected:
        raise CandidateLedgerError("Phase-1 specification is not canonical sorted JSON")
    try:
        spec = Phase1PairwiseSpec.model_validate_json(payload)
    except Exception as exc:
        raise CandidateLedgerError(f"invalid Phase-1 specification contract: {exc}") from exc
    return spec, payload


def _historical_pairwise_rows_bytes(payload: bytes) -> dict[tuple[str, str], dict[str, Any]]:
    rows = {}
    for raw_line in payload.splitlines():
        row = json.loads(raw_line)
        if row.get("template_id") != TASK_ID or row.get("is_refusal"):
            continue
        params = row.get("params") or {}
        pair = (params.get("person_a"), params.get("person_b"))
        if not all(isinstance(value, str) and value for value in pair):
            raise CandidateLedgerError("historical pairwise row lacks its semantic member tuple")
        if pair in rows:
            raise CandidateLedgerError(f"duplicate historical pairwise row for {pair}")
        rows[pair] = row
    return rows


def _historical_pairwise_rows(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    return _historical_pairwise_rows_bytes(path.read_bytes())


_PAIRWISE_WINDOW = (
    "the roll-call votes on bills and resolutions in the 118th House of Representatives "
    "(any question type)"
)


def regenerate_pairwise2_items(
    snapshot: FrozenSourceSnapshot,
    ledger: CandidateLedger,
    spec: Phase1PairwiseSpec,
) -> tuple[dict[str, Any], ...]:
    """Regenerate accepted prompts and gold using frozen bytes only; no DB or generator import."""
    people = {row["identity"]: row["values"] for row in snapshot.table_rows("people")}
    items = []
    for candidate in ledger.candidates:
        if (
            candidate.construction_class != "answerable_pair"
            or candidate.disposition != CandidateDisposition.ACCEPTED
            or candidate.rank >= spec.n_answerable
        ):
            continue
        person_a, person_b = candidate.entity_tuple
        agreements, shared_events = _pair_gold(snapshot, person_a, person_b)
        items.append(
            {
                "candidate_id": candidate.candidate_id,
                "historical_instance_id": f"{TASK_ID}:{spec.seed}:{person_a}:{person_b}",
                "template_id": TASK_ID,
                "params": {
                    "person_a": person_a,
                    "person_b": person_b,
                    "congress": "118",
                    "chamber": "house",
                    "split": spec.split,
                    "train_split": spec.train_split,
                },
                "prompt": (
                    f"Across {_PAIRWISE_WINDOW}, on how many did both "
                    f"{people[person_a]['name']} and {people[person_b]['name']} vote yea or nay "
                    "(shared_events), and on how many of those did they vote the same way "
                    "(agreements)?"
                ),
                "gold": {"agreements": agreements, "shared_events": shared_events},
                "grader": "fields",
                "is_refusal": False,
                "execution_mode": ExecutionMode.QUALIFICATION_ONLY.value,
                "analysis_only": True,
                "claim_eligible": False,
            }
        )
    return tuple(sorted(items, key=lambda item: item["candidate_id"]))


def build_phase1_evidence(
    conn,
    *,
    repo_root: Path,
    store,
    clerk_cache: Path,
) -> BuiltPhase1Evidence:
    """Build in one read-only repeatable-read transaction and always release its snapshot."""
    conn.rollback()
    prior_readonly = conn.readonly
    prior_isolation = conn.isolation_level
    conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
    try:
        return _build_phase1_evidence(
            conn,
            repo_root=repo_root,
            store=store,
            clerk_cache=clerk_cache,
        )
    finally:
        conn.rollback()
        conn.set_session(readonly=prior_readonly, isolation_level=prior_isolation)


def _build_phase1_evidence(
    conn,
    *,
    repo_root: Path,
    store,
    clerk_cache: Path,
) -> BuiltPhase1Evidence:
    """Build the complete U3 diagnostic closure; this function never promotes authority."""
    from .gold_audit import (
        audit_authoritative_xml_sample,
        audit_pairwise_boundaries,
        audit_pairwise_methods,
    )

    base_spec, base_spec_bytes = load_phase1_spec(
        repo_root / "lab/qualification/specs/phase1_pairwise2_v1.json"
    )
    training_ids, visible_training_ids, training_hashes = load_training_entity_census(
        repo_root / "lab/runs"
    )
    effective_spec = base_spec.model_copy(update={"training_member_ids": training_ids})

    schema_before = phase1_schema_material(conn)
    validate_phase1_schema_material(schema_before)
    rows = _export_phase1_rows_in_transaction(conn)
    schema_after = phase1_schema_material(conn)
    if schema_before != schema_after:
        raise SourceSnapshotError("live schema moved during Phase-1 export")
    window_health = phase1_window_health(rows)
    from lab.precompute import precompute

    precomputed = precompute(conn)
    precompute_output = {
        "excluded_events": dict(sorted(precomputed.excluded_events.items())),
        "completed_congresses": tuple(sorted(precomputed.completed_congresses)),
        "total_vote_records": precomputed.total_vote_records,
        "complete_events": tuple(sorted(precomputed.complete_events)),
    }
    dependency_digests = phase1_dependency_digests(
        repo_root=repo_root,
        schema_material=schema_before,
        precompute_output=precompute_output,
    )
    built_source = build_source_snapshot(rows, dependency_digests=dependency_digests)
    source_payload_ref = store.put_bytes(
        built_source.payload, media_type=built_source.manifest.snapshot.media_type
    )
    if source_payload_ref != built_source.manifest.snapshot:
        raise SourceSnapshotError("CAS identity disagrees with source snapshot manifest")
    source_manifest_ref = store.put_bytes(canonical_document_bytes(built_source.manifest))
    snapshot = load_source_snapshot(built_source.manifest, built_source.payload)

    base_spec_ref = store.put_bytes(base_spec_bytes)
    effective_spec_ref = store.put_bytes(canonical_document_bytes(effective_spec))
    ledger = build_candidate_ledger(snapshot, effective_spec)
    ledger_ref = store.put_bytes(canonical_document_bytes(ledger))

    historical_path = repo_root / "lab/runs/round6_twin_intake_instances.jsonl"
    historical_payload = historical_path.read_bytes()
    historical_rows = _historical_pairwise_rows_bytes(historical_payload)
    accepted = {
        entry.entity_tuple: entry
        for entry in ledger.candidates
        if entry.construction_class == "answerable_pair"
        and entry.disposition == CandidateDisposition.ACCEPTED
    }
    if set(accepted) != set(historical_rows):
        missing = sorted(set(accepted) - set(historical_rows))
        extra = sorted(set(historical_rows) - set(accepted))
        raise CandidateLedgerError(
            f"frozen answerable population moved: missing={missing}, extra={extra}"
        )
    regenerated_items = regenerate_pairwise2_items(snapshot, ledger, effective_spec)
    regenerated_by_pair = {
        (item["params"]["person_a"], item["params"]["person_b"]): item for item in regenerated_items
    }
    for pair, historical in historical_rows.items():
        regenerated = regenerated_by_pair[pair]
        for key in ("prompt", "gold", "grader", "is_refusal"):
            if regenerated[key] != historical[key]:
                raise CandidateLedgerError(
                    f"offline regeneration moved {key} for historical pair {pair}"
                )
    regenerated_ref = store.put_bytes(canonical_document_bytes(regenerated_items))
    pair_map = {entry.candidate_id: pair for pair, entry in accepted.items()}
    from lab.experiments.lift_instances import _pairwise_gold

    production_cursor = conn.cursor()
    try:
        production_gold = {
            entry.candidate_id: _pairwise_gold(production_cursor, *pair)
            for pair, entry in sorted(accepted.items())
        }
    finally:
        production_cursor.close()
    historical_gold = {
        entry.candidate_id: historical_rows[pair]["gold"] for pair, entry in accepted.items()
    }
    method_audit = audit_pairwise_methods(
        snapshot,
        pairs=pair_map,
        production_gold=production_gold,
        historical_gold=historical_gold,
    )
    method_ref = store.put_bytes(canonical_document_bytes(method_audit))
    boundary_audit = audit_pairwise_boundaries(snapshot, ledger)
    boundary_ref = store.put_bytes(canonical_document_bytes(boundary_audit))

    xml_by_event = {
        path.stem: path.read_bytes() for path in sorted(clerk_cache.glob("us-house-118-*.xml"))
    }
    authoritative_audit = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event=xml_by_event,
        sample_seed=effective_spec.authoritative_sample_seed,
        required_sample_size=effective_spec.authoritative_sample_size,
        sample_strata=effective_spec.authoritative_sample_strata,
    )
    for event_id, payload in xml_by_event.items():
        ref = store.put_bytes(payload, media_type="application/xml")
        expected = next(
            item for item in authoritative_audit.raw_artifacts if item.sha256 == ref.sha256
        )
        if ref != expected:
            raise SourceSnapshotError(f"raw authoritative CAS identity moved for {event_id}")
    authoritative_ref = store.put_bytes(canonical_document_bytes(authoritative_audit))

    dependency_inventory = {
        "schema_material": schema_before,
        "window_health": window_health,
        "precompute_output": precompute_output,
        "dependency_digests": dependency_digests,
        "training_input_sha256": training_hashes,
        "training_member_count": len(training_ids),
        "training_target_member_ids": training_ids,
        "model_visible_member_count": len(visible_training_ids),
        "execution_mode": ExecutionMode.QUALIFICATION_ONLY.value,
        "analysis_only": True,
        "claim_eligible": False,
    }
    historical_payloads = (
        (repo_root / "docs/plans/2026-07-10-rev6.1-fresh-twin-intake-prereg.md").read_bytes(),
        historical_payload,
        (repo_root / "lab/runs/round6_twin_intake_manifest.json").read_bytes(),
        (repo_root / "lab/runs/round6_twin_overlap_lift.pairwise2_118house.json").read_bytes(),
    )
    historical_refs = tuple(
        store.put_bytes(payload, media_type="text/plain") for payload in historical_payloads
    )
    blockers = {
        "independent_reviewer_approvals_missing",
        "zero_shared_contract_conflict_unresolved",
    }
    selected_twins = [
        entry
        for entry in ledger.candidates
        if entry.construction_class == "ambiguity_twin"
        and entry.rank < effective_spec.n_ambiguity_twins
    ]
    if any(entry.disposition != CandidateDisposition.ACCEPTED for entry in selected_twins):
        blockers.add("frozen_ambiguity_candidates_invalid")
    selected_member_ids = {
        person_id
        for entry in ledger.candidates
        if entry.rank
        < (
            effective_spec.n_answerable
            if entry.construction_class == "answerable_pair"
            else effective_spec.n_ambiguity_twins
        )
        for group in (entry.resolved_members or (entry.entity_tuple,))
        for person_id in group
        if re.fullmatch(r"[A-Z]\d{6}", person_id)
    }
    model_visible_overlap = tuple(sorted(selected_member_ids & set(visible_training_ids)))
    dependency_inventory["model_visible_selected_overlap"] = model_visible_overlap
    dependency_inventory["model_visible_exposure_policy"] = "unresolved"
    if model_visible_overlap:
        blockers.add("model_visible_entity_exposure_policy_unresolved")
    retrospective_predicates = tuple(
        item.predicate
        for item in effective_spec.predicate_provenance
        if not item.committed_before_first_data
    )
    dependency_inventory["retrospective_predicates"] = retrospective_predicates
    dependency_inventory["historical_r6intake0_authority"] = "retrospective_diagnostic_only"
    if retrospective_predicates:
        blockers.add("fresh_post_predicate_population_required")
    if not authoritative_audit.qualification_satisfied:
        blockers.add("preregistered_authoritative_source_sample_incomplete")
    blockers.add("preregistered_authoritative_item_sample_missing")
    blockers.add("production_public_tool_preflight_missing")
    if effective_spec.semantic_authority_status != "resolved":
        blockers.add("task_semantic_authority_unresolved")
    if effective_spec.task_contract.shortcut_evidence_status != "complete":
        blockers.add("shortcut_policy_not_validated")
    if not boundary_audit.passed:
        blockers.add("boundary_evidence_incomplete")
    dependency_ref = store.put_bytes(canonical_document_bytes(dependency_inventory))
    training_inputs = tuple(
        NamedArtifactRef(
            name=name,
            artifact=store.put_bytes((repo_root / "lab/runs" / name).read_bytes()),
        )
        for name in sorted(training_hashes)
    )

    manifest = Phase1EvidenceManifest(
        source_snapshot=source_payload_ref,
        source_manifest=source_manifest_ref,
        base_spec=base_spec_ref,
        effective_spec=effective_spec_ref,
        candidate_ledger=ledger_ref,
        regenerated_items=regenerated_ref,
        method_audit=method_ref,
        boundary_audit=boundary_ref,
        authoritative_source_audit=authoritative_ref,
        dependency_inventory=dependency_ref,
        training_inputs=training_inputs,
        historical_intake=historical_refs,
        blockers=tuple(sorted(blockers)),
    )
    manifest_ref = store.put_bytes(canonical_document_bytes(manifest))
    return BuiltPhase1Evidence(
        manifest=manifest,
        manifest_ref=manifest_ref,
        source_manifest=built_source.manifest,
        candidate_ledger=ledger,
        method_audit=method_audit,
        boundary_audit=boundary_audit,
        authoritative_audit=authoritative_audit,
    )


def _member_parent_split(person_id: str) -> str:
    digest = hashlib.sha256(f"{SPLIT_SALT}:{person_id}".encode()).hexdigest()
    return "dev" if int(digest[:8], 16) % 5 < 4 else "holdout"


def _member_train_split(person_id: str) -> str:
    digest = hashlib.sha256(f"{TRAIN_SPLIT_SALT}:{person_id}".encode()).hexdigest()
    return "train" if int(digest[:8], 16) % 4 < 3 else "eval"


def _hash_order(values: list[str], seed: int) -> list[str]:
    return sorted(
        values, key=lambda value: (hashlib.sha256(f"{seed}:{value}".encode()).hexdigest(), value)
    )


def _tokens(query: str) -> tuple[str, ...]:
    return tuple(token for token in query.lower().replace(",", " ").split() if token.isalpha())


def _resolve(people: dict[str, dict[str, Any]], query: str, eligible: set[str]) -> tuple[str, ...]:
    tokens = _tokens(query)
    if not tokens:
        return ()
    return tuple(
        sorted(
            person_id
            for person_id, row in people.items()
            if person_id in eligible
            if all(token in str(row.get("name", "")).lower() for token in tokens)
        )
    )


_STATE = re.compile(r"\[[DRIL]-([A-Z]{2})-(?:\d+|At Large)\]", re.IGNORECASE)
_WORDS = re.compile(r"[A-Za-z]+")


def _semantic_resolve(
    people: dict[str, dict[str, Any]], query: str, eligible: set[str]
) -> tuple[str, ...]:
    parts = query.split()
    state = (
        parts[-1].upper() if len(parts) > 1 and re.fullmatch(r"[A-Za-z]{2}", parts[-1]) else None
    )
    name_parts = parts[:-1] if state else parts
    wanted = {part.casefold() for part in name_parts}
    matches = []
    for person_id, row in people.items():
        if person_id not in eligible:
            continue
        label = str(row.get("name", ""))
        state_match = _STATE.search(label)
        if state and (state_match is None or state_match.group(1).upper() != state):
            continue
        name_text = label[: state_match.start()] if state_match else label
        words = {
            word.casefold()
            for word in _WORDS.findall(name_text)
            if word.casefold() not in {"rep", "sen"}
        }
        if wanted <= words:
            matches.append(person_id)
    return tuple(sorted(matches))


def _pair_gold(snapshot: FrozenSourceSnapshot, a: str, b: str) -> tuple[int, int]:
    positions = {
        person_id: {
            row["values"]["vote_event_id"]: row["values"]["option"]
            for row in snapshot.vote_rows_for_person(person_id)
        }
        for person_id in (a, b)
    }
    return _pair_gold_from_positions(positions, a, b)


def _pair_gold_from_positions(
    positions: dict[str, dict[str, str]], a: str, b: str
) -> tuple[int, int]:
    shared = agreements = 0
    for event in sorted(set(positions[a]) & set(positions[b])):
        option_a, option_b = positions[a][event], positions[b][event]
        if option_a in ("yea", "nay") and option_b in ("yea", "nay"):
            shared += 1
            agreements += int(option_a == option_b)
    return agreements, shared


def _source_closure(
    *, selector: str, selector_inputs: tuple[str, ...], refs: list[SourceRowRef]
) -> SourceClosure:
    unique = {(ref.table, ref.identity, ref.row_sha256): ref for ref in refs}
    ordered = tuple(unique[key] for key in sorted(unique))
    return SourceClosure(
        selector=selector,
        selector_inputs=selector_inputs,
        tables=tuple(sorted({ref.table for ref in ordered})),
        row_count=len(ordered),
        row_refs_sha256=sha256_digest(ordered),
    )


def member_source_refs(
    snapshot: FrozenSourceSnapshot, person_ids: tuple[str, ...]
) -> tuple[SourceRowRef, ...]:
    people = set(person_ids)
    refs = [snapshot.ref("people", person_id) for person_id in sorted(people)]
    event_ids: set[str] = set()
    for person_id in sorted(people):
        for row in snapshot.vote_rows_for_person(person_id):
            values = row["values"]
            refs.append(snapshot.ref("vote_records", row["identity"]))
            event_ids.add(values["vote_event_id"])
    bill_ids: set[str] = set()
    session_ids: set[str] = set()
    for event_id in sorted(event_ids):
        refs.append(snapshot.ref("vote_events", event_id))
        bill_id = snapshot.row("vote_events", event_id)["bill_id"]
        bill_ids.add(bill_id)
    for bill_id in sorted(bill_ids):
        refs.append(snapshot.ref("bills", bill_id))
        session_ids.add(snapshot.row("bills", bill_id)["session_id"])
    for session_id in sorted(session_ids):
        refs.append(snapshot.ref("sessions", session_id))
    return tuple(
        sorted(
            {(ref.table, ref.identity): ref for ref in refs}.values(),
            key=lambda ref: (ref.table, ref.identity),
        )
    )


def _member_determining_closure(
    snapshot: FrozenSourceSnapshot, person_ids: tuple[str, ...]
) -> SourceClosure:
    refs = member_source_refs(snapshot, person_ids)
    return _source_closure(
        selector="member-prompt-gold-closure/v1",
        selector_inputs=tuple(sorted(set(person_ids))),
        refs=list(refs),
    )


def _candidate_id(
    snapshot: FrozenSourceSnapshot, spec_digest: str, kind: str, entities: tuple[str, ...]
) -> str:
    return sha256_digest(
        {
            "source_manifest": sha256_digest(snapshot.manifest),
            "spec": spec_digest,
            "class": kind,
            "entities": entities,
        }
    )


def build_candidate_ledger(
    snapshot: FrozenSourceSnapshot, spec: Phase1PairwiseSpec
) -> CandidateLedger:
    people = {row["identity"]: row["values"] for row in snapshot.table_rows("people")}
    vote_rows = snapshot.table_rows("vote_records")
    eligible = {row["values"]["person_id"] for row in vote_rows}
    positions = {person_id: {} for person_id in eligible}
    for source_row in vote_rows:
        record = source_row["values"]
        positions[record["person_id"]][record["vote_event_id"]] = record["option"]
    construction_universe_closure = _source_closure(
        selector="eligible-roster-and-name-resolution/v1",
        selector_inputs=(),
        refs=[
            *(snapshot.ref("people", row["identity"]) for row in snapshot.table_rows("people")),
            *(snapshot.ref("vote_records", row["identity"]) for row in vote_rows),
        ],
    )
    roster = sorted(eligible)
    if spec.apply_repository_splits:
        roster = [
            pid
            for pid in roster
            if _member_parent_split(pid) == spec.split
            and _member_train_split(pid) == spec.train_split
        ]
    spec_digest = sha256_digest(spec)
    entries: list[CandidateEntry] = []
    ordered = _hash_order(roster, spec.seed)
    pairs = [(ordered[index], ordered[index + 1]) for index in range(0, len(ordered) - 1, 2)]
    for rank, (person_a, person_b) in enumerate(pairs):
        selected = rank < spec.n_answerable
        reasons = []
        for person_id in (person_a, person_b):
            if _resolve(people, str(people[person_id]["name"]), eligible) != (person_id,):
                reasons.append("unintended_name_ambiguity")
            if person_id in spec.training_member_ids:
                reasons.append("training_entity_overlap")
        disposition = (
            CandidateDisposition.NOT_SELECTED
            if not selected
            else CandidateDisposition.REJECTED
            if reasons
            else CandidateDisposition.ACCEPTED
        )
        refs = tuple(
            sorted(
                (snapshot.ref("people", person_a), snapshot.ref("people", person_b)),
                key=lambda ref: (ref.table, ref.identity),
            )
        )
        entries.append(
            CandidateEntry(
                candidate_id=_candidate_id(
                    snapshot, spec_digest, "answerable_pair", (person_a, person_b)
                ),
                construction_class="answerable_pair",
                rank=rank,
                entity_tuple=(person_a, person_b),
                disposition=disposition,
                selected=selected,
                valid=not reasons,
                rejection_reasons=tuple(sorted(set(reasons))),
                source_rows=refs,
                determining_closure=_member_determining_closure(snapshot, (person_a, person_b)),
                resolution_universe_sha256=construction_universe_closure.row_refs_sha256,
            )
        )

    query_pairs = [f"{a}|{b}" for a, b in itertools.combinations(spec.ambiguous_queries, 2)]
    for rank, packed in enumerate(_hash_order(query_pairs, spec.seed)):
        query_a, query_b = packed.split("|", 1)
        selected = rank < spec.n_ambiguity_twins
        matches_a = _resolve(people, query_a, eligible)
        matches_b = _resolve(people, query_b, eligible)
        semantic_a = _semantic_resolve(people, query_a, eligible)
        semantic_b = _semantic_resolve(people, query_b, eligible)
        reasons = []
        if (
            len(matches_a) < spec.minimum_ambiguity_matches
            or len(matches_b) < spec.minimum_ambiguity_matches
        ):
            reasons.append("insufficient_ambiguity")
        if set(matches_a) & set(matches_b):
            reasons.append("overlapping_entity_resolution")
        if set(matches_a + matches_b) & set(spec.training_member_ids):
            reasons.append("training_entity_overlap")
        if spec.require_semantic_ambiguity and (
            len(semantic_a) < spec.minimum_ambiguity_matches
            or len(semantic_b) < spec.minimum_ambiguity_matches
            or matches_a != semantic_a
            or matches_b != semantic_b
        ):
            reasons.append("pseudo_ambiguity")
        if spec.require_distinct_ambiguity_gold:
            golds = {
                _pair_gold_from_positions(positions, a, b)
                for a in matches_a
                for b in matches_b
                if a != b
            }
            if len(golds) < 2:
                reasons.append("non_substantive_ambiguity")
        disposition = (
            CandidateDisposition.NOT_SELECTED
            if not selected
            else CandidateDisposition.REJECTED
            if reasons
            else CandidateDisposition.ACCEPTED
        )
        match_ids = tuple(sorted(set(matches_a + matches_b)))
        refs = tuple(snapshot.ref("people", person_id) for person_id in match_ids)
        entries.append(
            CandidateEntry(
                candidate_id=_candidate_id(
                    snapshot, spec_digest, "ambiguity_twin", (query_a, query_b)
                ),
                construction_class="ambiguity_twin",
                rank=rank,
                entity_tuple=(query_a, query_b),
                disposition=disposition,
                selected=selected,
                valid=not reasons,
                rejection_reasons=tuple(sorted(set(reasons))),
                resolved_members=(matches_a, matches_b),
                semantic_members=(semantic_a, semantic_b),
                source_rows=refs,
                determining_closure=_member_determining_closure(snapshot, match_ids),
                resolution_universe_sha256=construction_universe_closure.row_refs_sha256,
            )
        )

    entries.sort(key=lambda item: (item.construction_class, item.rank, item.candidate_id))
    rates = {}
    for construction_class in ("ambiguity_twin", "answerable_pair"):
        group = [item for item in entries if item.construction_class == construction_class]
        rates[construction_class] = CandidateRate(
            total=len(group),
            accepted=sum(item.disposition == CandidateDisposition.ACCEPTED for item in group),
            rejected=sum(item.disposition == CandidateDisposition.REJECTED for item in group),
            not_selected=sum(
                item.disposition == CandidateDisposition.NOT_SELECTED for item in group
            ),
            selected=sum(item.selected for item in group),
            unselected=sum(not item.selected for item in group),
            valid=sum(item.valid for item in group),
            invalid=sum(not item.valid for item in group),
        )
    base = {
        "schema_version": LEDGER_SCHEMA,
        "task_id": TASK_ID,
        "source_snapshot_sha256": snapshot.manifest.snapshot.sha256,
        "source_manifest_sha256": sha256_digest(snapshot.manifest),
        "spec_sha256": spec_digest,
        "construction_universe_closure": construction_universe_closure,
        "candidates": tuple(entries),
        "rates": rates,
        "accepted_count": sum(
            item.disposition == CandidateDisposition.ACCEPTED for item in entries
        ),
        "execution_mode": ExecutionMode.QUALIFICATION_ONLY,
        "analysis_only": True,
        "claim_eligible": False,
    }
    return CandidateLedger(**base, ledger_sha256=sha256_digest(base))
