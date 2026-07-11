"""Operator-facing completeness semantics for the qualification registry."""

from __future__ import annotations

import json

from lab.qualification.cli import main


def test_default_check_fails_for_an_explicit_all_draft_portfolio(tmp_path, capsys):
    root = tmp_path / "registry"
    assert main(
        [
            "--root",
            str(root),
            "bootstrap",
            "--actor",
            "test",
            "--timestamp",
            "2026-07-10T00:00:00Z",
        ]
    ) == 0
    capsys.readouterr()

    assert main(["--root", str(root), "check"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["inventory_valid"] is True
    assert payload["qualification_complete"] is False
    assert payload["incomplete"]
    assert all(item["state"] == "draft" for item in payload["incomplete"])


def test_inventory_only_check_distinguishes_registration_from_qualification(tmp_path, capsys):
    root = tmp_path / "registry"
    assert main(
        [
            "--root",
            str(root),
            "bootstrap",
            "--actor",
            "test",
            "--timestamp",
            "2026-07-10T00:00:00Z",
        ]
    ) == 0
    capsys.readouterr()

    assert main(
        [
            "--root",
            str(root),
            "check",
            "--inventory-only",
        ]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["inventory_valid"] is True
    assert payload["qualification_complete"] is False


def test_checkpoint_heads_writes_canonical_external_anchor_candidate(tmp_path, capsys):
    root = tmp_path / "registry"
    checkpoint = tmp_path / "trusted-heads.json"
    assert main(
        [
            "--root",
            str(root),
            "bootstrap",
            "--actor",
            "test",
            "--timestamp",
            "2026-07-10T00:00:00Z",
        ]
    ) == 0
    capsys.readouterr()

    assert main(["--root", str(root), "checkpoint-heads", "--output", str(checkpoint)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["heads"] > 0
    assert checkpoint.read_bytes().endswith(b"\n")
    assert json.loads(checkpoint.read_text(encoding="utf-8"))
