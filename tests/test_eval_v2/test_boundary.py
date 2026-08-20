from __future__ import annotations

import ast
import importlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = ROOT / "lab" / "eval_v2"
FREEZE_NOTE = ROOT / "docs" / "reviews" / "2026-07-23-evaluation-runtime-freeze.md"
INVENTORY = PACKAGE_ROOT / "fixtures" / "u8b_pairwise_inventory_v1.json"


def _import_targets(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            targets.add(node.module)
    return targets


def test_eval_v2_package_is_the_active_clean_boundary() -> None:
    module = importlib.import_module("lab.eval_v2")

    assert module.ACTIVE_EVALUATION_SCHEMA == "eval-v2"
    assert module.LEGACY_QUALIFICATION_RUNTIME == "frozen-read-only"


def test_eval_v2_never_imports_legacy_qualification_runtime() -> None:
    python_files = sorted(PACKAGE_ROOT.rglob("*.py"))
    assert python_files, "the clean evaluation package must exist"

    forbidden: list[tuple[Path, str]] = []
    for path in python_files:
        for target in _import_targets(path):
            if target == "lab.qualification" or target.startswith("lab.qualification."):
                forbidden.append((path.relative_to(ROOT), target))

    assert forbidden == []


def test_legacy_runtime_freeze_is_documented() -> None:
    note = FREEZE_NOTE.read_text(encoding="utf-8")

    assert "FROZEN FOR NEW SCIENTIFIC EXECUTION" in note
    assert "u8b_gate2_active_primary_v1" in note
    assert "u8b_gate2_active_replacement_v1" in note
    assert "No provider calls" in note


def test_pairwise_inventory_resolves_all_48_preserved_rows_without_legacy_code() -> None:
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    protocol_path = ROOT / inventory["protocol_path"]
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    schedule = {row["position"]: row for row in protocol["schedule"]}

    resolved: list[tuple[int, str, str]] = []
    for position in range(
        inventory["logical_positions"]["first"],
        inventory["logical_positions"]["last"] + 1,
    ):
        relative_raw = inventory["replacement_raw_by_position"].get(
            str(position),
            inventory["primary_raw_pattern"].format(position=position),
        )
        raw = json.loads((ROOT / relative_raw).read_text(encoding="utf-8"))
        assert raw["candidate_id"] == schedule[position]["candidate_id"]
        resolved.append((position, raw["candidate_id"], relative_raw))

    assert len(resolved) == inventory["expected_counts"]["total"]
    assert len({candidate_id for _, candidate_id, _ in resolved}) == 48
    assert inventory["expected_counts"] == {
        "answerable": 38,
        "refusal": 10,
        "total": 48,
    }


def test_pairwise_inventory_names_an_independently_portable_source_snapshot() -> None:
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    archive_path = ROOT / inventory["source_snapshot"]["archive_path"]

    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())

    assert set(inventory["source_snapshot"]["required_members"]) <= names
    assert inventory["source_snapshot"]["source_snapshot_sha256"] == (
        "1ad70ce85c0b80b2c8e2b694a58915a2663d02f9604ab4bd7468c79b1b807e04"
    )
    assert inventory["source_snapshot"]["selected_identities_sha256"] == (
        "1053e9ec3bd6e44a3647dd6987f6fa6cc0093e36cb1f7d715f79fa85dc84d782"
    )
    assert inventory["pairwise_coverage_path"] == (
        "lab/qualification/specs/u8b_gate2_pairwise_coverage.jsonl"
    )
