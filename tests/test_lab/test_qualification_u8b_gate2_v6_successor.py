import json
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.canonical import sha256_digest
from lab.qualification.experiment_spec import RuntimeDependencyContract, RuntimeDependencyPin
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution
from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
from lab.qualification.u8b_gate2_v2_production import (
    ProductionResult,
    execute_primary_v6,
    main,
)
from lab.qualification.u8b_gate2_v2_runtime import RunSummary
from lab.qualification.u8b_gate2_v5_execution import (
    create_primary_execution_proposal_v5,
)
from lab.qualification.u8b_gate2_v6_execution import (
    CLOSED_V5_JOURNAL_SHA256,
    CLOSED_V5_JOURNAL_TAIL_SHA256,
    CLOSED_V5_RAW_MANIFEST_SHA256,
    PRIMARY_CLOSURE_V6_PATH,
    PRIMARY_GRANT_V6_PATH,
    PRIMARY_JOURNAL_V6_PATH,
    PRIMARY_PROPOSAL_V5_RECORD_SHA256,
    PRIMARY_PROPOSAL_V6_PATH,
    PRIMARY_RAW_V6_DIR,
    PRIMARY_RUN_V6_NAMESPACE,
    RETAINED_SCIENTIFIC_LIABILITY_USD,
    SCHEDULED_PRIMARY_DEBIT_USD,
    SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD,
    create_execution_grant_v6,
    create_primary_execution_proposal_v6,
    verify_grant_v6,
)

REPO = Path(__file__).resolve().parents[2]


def _runtime() -> RuntimeDependencyContract:
    pin = RuntimeDependencyPin(path="lab/example.py", sha256="1" * 64, size_bytes=10)
    return RuntimeDependencyContract(
        implementation_commit_sha="1" * 40,
        implementation_tree_sha="2" * 40,
        dependencies=(pin,),
        dependency_set_sha256=sha256_digest((pin,)),
    )


def _distributions() -> tuple[RuntimeDistribution, ...]:
    names = ("claude-agent-sdk", "tinker", "tinker-cookbook", "tokenizers", "transformers")
    return tuple(
        RuntimeDistribution(
            name=name,
            version="1.0",
            record_sha256=f"{index + 1:x}" * 64,
            installed_files_sha256=f"{index + 6:x}" * 64,
            installed_file_count=1,
        )
        for index, name in enumerate(names)
    )


def _proposal_v6():
    return create_primary_execution_proposal_v6(
        protocol_record_sha256="a" * 64,
        primary_schedule_sha256="b" * 64,
        reserve_order_sha256="c" * 64,
        implementation=_runtime(),
        runtime_distributions=_distributions(),
    )


def test_v6_preserves_v5_science_and_updates_only_successor_accounting() -> None:
    v5 = create_primary_execution_proposal_v5(
        protocol_record_sha256="a" * 64,
        primary_schedule_sha256="b" * 64,
        reserve_order_sha256="c" * 64,
        implementation=_runtime(),
        runtime_distributions=_distributions(),
    )
    proposal = _proposal_v6()
    grant = create_execution_grant_v6(proposal)

    verify_grant_v6(proposal, grant)
    assert proposal.provider_policy == v5.provider_policy
    assert proposal.price_certification == v5.price_certification
    assert proposal.primary_schedule_sha256 == v5.primary_schedule_sha256
    assert proposal.dormant_reserve_order_sha256 == v5.dormant_reserve_order_sha256
    assert proposal.supersedes_closed_proposal_sha256 == PRIMARY_PROPOSAL_V5_RECORD_SHA256
    assert proposal.closed_v5_journal_sha256 == CLOSED_V5_JOURNAL_SHA256
    assert proposal.closed_v5_journal_tail_sha256 == CLOSED_V5_JOURNAL_TAIL_SHA256
    assert proposal.closed_v5_raw_manifest_sha256 == CLOSED_V5_RAW_MANIFEST_SHA256
    assert proposal.closed_v5_raw_captures == 81
    assert proposal.run_namespace == PRIMARY_RUN_V6_NAMESPACE
    assert proposal.scheduled_primary_debit_usd == SCHEDULED_PRIMARY_DEBIT_USD
    assert proposal.retained_scientific_liability_usd == RETAINED_SCIENTIFIC_LIABILITY_USD
    assert proposal.experiment_debit_cap_usd == SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD
    assert Decimal(proposal.experiment_debit_cap_usd) == Decimal(
        proposal.scheduled_primary_debit_usd
    ) + Decimal(proposal.retained_scientific_liability_usd)
    assert grant.proposal_record_sha256 == proposal.record_sha256
    with pytest.raises(ValueError, match="permission-bearing"):
        verify_grant_v6(
            proposal,
            grant.model_copy(update={"experiment_debit_cap_usd": "0.00"}),
        )


def test_v6_entrypoint_uses_fresh_paths_and_successor_liability(monkeypatch) -> None:
    sentinel_guard = object()
    sentinel_result = object()
    seen = {}

    def fake_from_repo(cls, repo, **kwargs):
        seen["guard_repo"] = repo
        seen["guard_kwargs"] = kwargs
        return sentinel_guard

    monkeypatch.setattr(
        Gate2V2ProviderGuard,
        "from_repo",
        classmethod(fake_from_repo),
    )

    def fake_execute(repo, **kwargs):
        seen["repo"] = repo
        seen["execute_kwargs"] = kwargs
        return sentinel_result

    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production.execute_primary_production",
        fake_execute,
    )

    assert execute_primary_v6(REPO) is sentinel_result
    assert seen["guard_kwargs"] == {
        "proposal_path": PRIMARY_PROPOSAL_V6_PATH,
        "grant_path": PRIMARY_GRANT_V6_PATH,
    }
    assert seen["execute_kwargs"]["journal_path"] == REPO / PRIMARY_JOURNAL_V6_PATH
    assert seen["execute_kwargs"]["raw_capture_dir"] == REPO / PRIMARY_RAW_V6_DIR
    assert seen["execute_kwargs"]["closure_path"] == REPO / PRIMARY_CLOSURE_V6_PATH
    assert seen["execute_kwargs"]["hard_cap_usd"] == Decimal(SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD)
    assert seen["execute_kwargs"]["retained_liability_usd"] == Decimal(
        RETAINED_SCIENTIFIC_LIABILITY_USD
    )


def test_v6_guard_requires_its_exact_grant_before_preflight() -> None:
    proposal = _proposal_v6()
    checks: list[str] = []

    missing = Gate2V2ProviderGuard.for_testing(
        proposal,
        None,
        preflight=lambda: checks.append("preflight"),
    )
    with pytest.raises(RuntimeError, match="grant"):
        missing.revalidate_before_provider()
    assert checks == []

    admitted = Gate2V2ProviderGuard.for_testing(
        proposal,
        create_execution_grant_v6(proposal),
        preflight=lambda: checks.append("preflight"),
    )
    admitted.revalidate_before_provider()
    assert checks == ["preflight"]


def test_cli_execute_v6_reports_primary_result(monkeypatch, capsys) -> None:
    complete = ProductionResult(
        summary=RunSummary(
            status="COMPLETE/PRIMARY",
            outcome_counts={"completed": 162},
            attempted_positions=tuple(range(162)),
            unused_positions=(),
            admitted_rows=162,
        ),
        episodes=(),
        closure_payload=b"{}",
        external_provider_calls=0,
    )
    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production.execute_primary_v6",
        lambda _repo: complete,
    )

    assert main(["execute-v6", "--repo", str(REPO)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETE/PRIMARY"
