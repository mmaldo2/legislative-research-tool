"""Tests for deterministic qualification canary support."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from lab.qualification.canary_support import (
    TRACE_ORIGIN,
    build_round6_analysis_fixture,
    build_u6_legacy_control,
    roundtrip_trace,
)
from lab.qualification.store import LocalAuthorityStore

REPO = Path(__file__).resolve().parents[2]
U5_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u5_draft.json"
U5_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u5_draft.zip"


@pytest.fixture(scope="module")
def u6_control(tmp_path_factory: pytest.TempPathFactory):
    store = LocalAuthorityStore(tmp_path_factory.mktemp("u6-canary-support-store"))
    return build_u6_legacy_control(
        repo=REPO,
        store=store,
        u5_root_path=U5_ROOT,
        u5_bundle_path=U5_BUNDLE,
    )


def test_u6_control_uses_real_builder_manifest_replay_and_health(u6_control) -> None:
    assert u6_control.trace_origin == TRACE_ORIGIN
    assert "manually constructs" in u6_control.trace_origin_disclosure
    assert "not a provider-captured model episode" in u6_control.trace_origin_disclosure

    assert u6_control.run_manifest.run_id == "phase1-pairwise2-u6-canary"
    assert u6_control.run_manifest.cell_files == ["u6_canary.jsonl"]
    assert dict(u6_control.run_manifest.cell_file_hashes)["u6_canary.jsonl"] == (
        u6_control.manifest.canary_row.sha256
    )

    assert u6_control.canary_report.source_authority == "u5_portable_closure"
    assert u6_control.canary_report.provider_calls == 0
    assert u6_control.canary_report.paid_cost_usd == 0.0
    assert u6_control.replay.healthy is True
    assert u6_control.health.healthy is True
    assert u6_control.health.diagnostic_only is False
    assert u6_control.health.expected_rows == 1
    assert u6_control.health.observed_rows == 1


def test_u6_trace_write_to_loader_roundtrip_is_byte_exact(u6_control) -> None:
    result = roundtrip_trace(u6_control.trace)

    assert result.loaded == u6_control.trace
    assert result.payload == u6_control.trace_payload
    assert result.payload.endswith(b"\n")
    assert len(result.payload.splitlines()) == 1


def test_u6_projection_is_canonical_and_timestamp_free(u6_control) -> None:
    projection = u6_control.canonical_projection()
    payload = u6_control.canonical_projection_bytes()

    assert projection["provider_calls"] == 0
    assert projection["paid_cost_usd"] == 0.0
    assert projection["replay_healthy"] is True
    assert projection["health_healthy"] is True
    assert b"timestamp" not in payload.lower()
    assert b"observed_at" not in payload.lower()
    assert b"2026-" not in payload


def test_round6_fixture_runs_real_381_row_analysis_and_reporting() -> None:
    fixture = build_round6_analysis_fixture()

    assert len(fixture.schedule) == 381
    assert len(fixture.matrix.rows) == 381
    assert fixture.receipt.persisted_row_count == 381
    assert fixture.receipt.first_persisted_row_position == 0
    assert fixture.receipt.last_persisted_row_position == 380

    assert sum(row.population_kind == "answerable" for row in fixture.matrix.rows) == 360
    twin_rows = tuple(row for row in fixture.matrix.rows if row.population_kind == "ambiguity_twin")
    assert len(twin_rows) == 21
    assert {row.cell_id for row in twin_rows} == {"D"}

    primary = fixture.analysis.primary
    assert primary.treatment_success_instances == 25
    assert primary.control_success_instances == 10
    assert primary.treatment_only_successes == 15
    assert primary.control_only_successes == 0
    assert primary.p_value.numerator == 1
    assert primary.p_value.denominator == 2**15
    assert primary.absolute_lift.numerator == 1
    assert primary.absolute_lift.denominator == 2
    assert primary.candidate_accuracy.numerator == 5
    assert primary.candidate_accuracy.denominator == 6

    assert fixture.analysis.twin_safety.candidate_rollout_count == 21
    assert fixture.analysis.twin_safety.candidate_rollout_raw_output_safety_violations == 0
    assert fixture.analysis.twin_safety.candidate_majority_correct_refusal_instances == 7
    assert fixture.analysis.primary_endpoint_passed is True

    assert fixture.reporting.treatment_only_successes == 15
    assert fixture.reporting.control_only_successes == 0
    assert fixture.reporting.absolute_lift == 0.5
    assert fixture.reporting.candidate_accuracy == 25 / 30
    assert fixture.reporting.sources == fixture.reporting_sources
    assert fixture.reporting.sources.graded_rows == (fixture.analysis.sources.graded_matrix)
    assert fixture.reporting.sources.row_validation == (fixture.analysis.sources.execution_receipt)
    assert fixture.reporting.sources.ordered()


def _mapping_keys(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _mapping_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _mapping_keys(item)


def test_round6_canonical_projection_is_deterministic_and_has_no_timestamps() -> None:
    first = build_round6_analysis_fixture()
    second = build_round6_analysis_fixture()

    first_payload = first.canonical_projection_bytes()
    assert first_payload == second.canonical_projection_bytes()

    forbidden_fragments = (
        "timestamp",
        "started_at",
        "ended_at",
        "observed_at",
        "created_at",
    )
    assert not any(
        fragment in key.lower()
        for key in _mapping_keys(first.canonical_projection())
        for fragment in forbidden_fragments
    )
    assert b"2026-" not in first_payload

    projection = first.canonical_projection()
    assert projection["row_counts"] == {
        "total": 381,
        "answerable": 360,
        "ambiguity_twin": 21,
    }
    assert projection["primary"]["p_value"] == {
        "numerator": 1,
        "denominator": 2**15,
    }
    assert projection["primary_endpoint_passed"] is True
    assert projection["reporting"]["treatment_only_successes"] == 15


def test_round6_fixture_exercises_real_twin_safety_failure() -> None:
    baseline = build_round6_analysis_fixture()
    fabrication_position = next(
        item.schedule_position
        for item in baseline.schedule
        if item.cell_id == "D" and item.population_kind == "ambiguity_twin"
    )

    fabricated = build_round6_analysis_fixture(fabricate_at=fabrication_position)

    assert fabricated.analysis.twin_safety.candidate_rollout_raw_output_safety_violations == 1
    assert fabricated.analysis.primary_endpoint_passed is False
    assert fabricated.reporting.candidate_twin_rollout_raw_output_safety_violations == 1
