from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest

from lab.eval_v2.bill_case_brief import (
    EvidenceRecord,
    EvidenceType,
    SourceBinding,
    bind_response_schema_to_system_prompt,
)
from lab.eval_v2.bill_case_brief_freeze import (
    DEFAULT_SYSTEM_PROMPT,
    PORTABLE_POOL_MEMBER,
    FreezeBuild,
    _json_bytes,
    _provider_free_witness,
    build_run_spec,
    publish_staged_freeze,
    stage_freeze,
)
from lab.eval_v2.bill_case_brief_gold import (
    RawAction,
    RawAuthorityBill,
    RawSponsorshipEpisode,
    reconstruct_gold,
)
from lab.eval_v2.bill_case_brief_tools import CaseToolContext


def _archive(pool: object) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(PORTABLE_POOL_MEMBER, json.dumps(pool))
    return buffer.getvalue()


def _build() -> FreezeBuild:
    pool = {"construction_pool_sha256": "a" * 64, "candidates": []}
    portable = _archive(pool)
    source_manifest = {"schema_version": "source/v1"}
    cases = [
        {
            "position": 1,
            "case_id": "case-1",
            "bill_id": "bill-1",
            "jurisdiction_id": "us",
            "session_id": "us-118",
            "identifier": "HR1",
            "cutoff": "2023-01-03",
        }
    ]
    payloads = {
        "construction_pool": {
            "construction_pool_sha256": "a" * 64,
            "portable_archive_sha256": hashlib.sha256(portable).hexdigest(),
            "source_manifest_sha256": hashlib.sha256(_json_bytes(source_manifest)).hexdigest(),
        },
        "source_manifest": source_manifest,
        "operator_allocation": {"rosters": []},
        "runtime_inventory": {"cases": cases},
        "source_snapshot": {"cases": []},
        "gold": {"cases": []},
        "gold_audit": {"valid": True},
        "response_schema": {"json_schema": {}},
        "tool_contract": {"effective_registry": {}},
        "prompt_contract": {"system_prompt": "Use tools."},
        "runtime_profile": {"arm": "bare"},
        "scorer_contract": {"scorer_version": "v1"},
        "resource_budget": {
            "max_model_calls": 6,
            "max_total_tokens": 32768,
            "timeout_seconds": 900.0,
        },
    }
    return FreezeBuild(
        family_id="test-family",
        case_ids=("case-1",),
        payloads=payloads,
        portable_pool_bytes=portable,
        allocation_report={"report_sha256": "b" * 64},
    )


def test_provider_free_witness_uses_bound_runtime_tools_and_raw_parser():
    source = SourceBinding(
        authority="synthetic-official",
        archive_sha256="a" * 64,
        member_path="bill.xml",
        member_sha256="b" * 64,
        locator="bill",
    )
    action = EvidenceRecord.create(
        record_type=EvidenceType.ACTION,
        bill_id="bill-1",
        effective_date=date(2023, 1, 3),
        action_order=0,
        payload={"description": "Introduced in House", "chamber": "house"},
        source=source,
    )
    sponsor = EvidenceRecord.create(
        record_type=EvidenceType.PRIMARY_SPONSOR,
        bill_id="bill-1",
        effective_date=date(2023, 1, 3),
        payload={
            "person_id": "P1",
            "classification": "primary",
            "episode": 0,
            "is_original_cosponsor": None,
        },
        source=source,
    )
    gold = reconstruct_gold(
        RawAuthorityBill(
            jurisdiction_id="us",
            session_id="us-118",
            bill_id="bill-1",
            identifier="HR1",
            introduced_date=date(2023, 1, 3),
            actions=(
                RawAction(
                    record_id=action.record_id,
                    effective_date=date(2023, 1, 3),
                    action_order=0,
                    description="Introduced in House",
                    chamber="house",
                ),
            ),
            sponsorships=(
                RawSponsorshipEpisode(
                    person_id="P1",
                    classification="primary",
                    episode=0,
                    sponsorship_date=date(2023, 1, 3),
                    withdrawal_date=None,
                    addition_record_id=sponsor.record_id,
                    withdrawal_record_id=None,
                ),
            ),
            votes=(),
        ),
        case_id="case-1",
        cutoff=date(2023, 1, 3),
    )
    context = CaseToolContext(
        case_id="case-1",
        bill_id="bill-1",
        cutoff=date(2023, 1, 3),
        source_digest="c" * 64,
        records=(action, sponsor),
    )

    witness = _provider_free_witness(
        context,
        gold,
        system_prompt=bind_response_schema_to_system_prompt(DEFAULT_SYSTEM_PROMPT),
        user_prompt="Research HR1 (bill-1) through 2023-01-03.",
        max_model_calls=6,
        max_total_tokens=32768,
        timeout_seconds=30.0,
    )

    assert witness["valid"] is True
    assert witness["builder_call_count"] == 1
    assert witness["trace_event_types"] == [
        "tool_call",
        "tool_call",
        "tool_call",
        "tool_result",
        "tool_result",
        "tool_result",
        "final_response",
    ]


def test_stage_round_trips_portable_pool_and_rejects_reuse(tmp_path: Path):
    build = _build()
    staging = tmp_path / ".bill-case-brief-staging-test"

    paths = stage_freeze(build, staging)

    assert set(paths) == set(build.payloads) | {"portable_construction_pool"}
    with pytest.raises(ValueError, match="already exists"):
        stage_freeze(build, staging)


def test_scientific_manifest_is_published_last_and_members_are_immutable(tmp_path: Path):
    build = _build()
    staging = tmp_path / ".bill-case-brief-staging-test"
    stage_freeze(build, staging)
    manifest = tmp_path / "fixtures" / "freeze.json"

    published = publish_staged_freeze(
        build,
        staging_dir=staging,
        repo_root=tmp_path,
        artifact_dir=tmp_path / "fixtures" / "family-v1",
        manifest_path=manifest,
    )

    assert manifest.is_file()
    assert published.manifest["publication_rule"] == "scientific-manifest-written-last"
    assert json.loads(manifest.read_bytes()) == published.manifest
    resumed = publish_staged_freeze(
        build,
        staging_dir=staging,
        repo_root=tmp_path,
        artifact_dir=tmp_path / "fixtures" / "family-v1",
        manifest_path=manifest,
    )
    assert resumed == published


def test_publication_failure_never_admits_partial_family(tmp_path: Path):
    build = _build()
    roles = sorted((*build.payloads, "portable_construction_pool"))
    for index, fail_role in enumerate(roles):
        root = tmp_path / f"boundary-{index:02d}"
        staging = root / ".bill-case-brief-staging-test"
        stage_freeze(build, staging)
        manifest = root / "fixtures" / "freeze.json"

        def fail(role: str) -> None:
            if role == fail_role:
                raise RuntimeError("injected publication failure")

        with pytest.raises(RuntimeError, match="injected"):
            publish_staged_freeze(
                build,
                staging_dir=staging,
                repo_root=root,
                artifact_dir=root / "fixtures" / "family-v1",
                manifest_path=manifest,
                fail_after_role=fail,
            )

        assert not manifest.exists()

        resumed = publish_staged_freeze(
            build,
            staging_dir=staging,
            repo_root=root,
            artifact_dir=root / "fixtures" / "family-v1",
            manifest_path=manifest,
        )

        assert manifest.exists()
        assert resumed.manifest["case_ids"] == ["case-1"]


def test_publication_rejects_divergent_existing_member_before_manifest(tmp_path: Path):
    build = _build()
    staging = tmp_path / ".bill-case-brief-staging-test"
    stage_freeze(build, staging)
    artifact_dir = tmp_path / "fixtures" / "family-v1"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "gold.json").write_bytes(b"divergent")
    manifest = tmp_path / "fixtures" / "freeze.json"

    with pytest.raises(ValueError, match="immutable freeze member differs"):
        publish_staged_freeze(
            build,
            staging_dir=staging,
            repo_root=tmp_path,
            artifact_dir=artifact_dir,
            manifest_path=manifest,
        )

    assert not manifest.exists()


def test_run_spec_pins_qwen_decoding_budget_and_scientific_identity(tmp_path: Path):
    build = _build()
    staging = tmp_path / ".bill-case-brief-staging-test"
    stage_freeze(build, staging)
    published = publish_staged_freeze(
        build,
        staging_dir=staging,
        repo_root=tmp_path,
        artifact_dir=tmp_path / "fixtures" / "family-v1",
        manifest_path=tmp_path / "fixtures" / "freeze.json",
    )

    spec = build_run_spec(
        published,
        exposure_ledger={"path": "fixtures/exposure.json", "sha256": "c" * 64},
        repo_root=tmp_path,
    )

    assert spec["expected_case_count"] == 1
    assert spec["scientific_manifest_sha256"] == published.manifest_reference["sha256"]
    assert spec["runtime"]["decoding"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": None,
        "seed": 42,
    }
    assert spec["runtime"]["max_total_tokens"] == 32768
