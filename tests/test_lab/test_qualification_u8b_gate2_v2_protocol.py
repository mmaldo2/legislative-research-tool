from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.u8b_gate2_v2_protocol import (
    PRIMARY_EXPERIMENT_DEBIT_CAP_USD,
    PRIMARY_TINKER_MAXIMUM_USD,
    build_gate2_v2_protocol,
    derive_teacher_budget,
    parse_successful_costs,
)

REPO = Path(__file__).resolve().parents[2]


def test_protocol_reproduces_exact_teacher_and_tinker_cost_contract() -> None:
    protocol = build_gate2_v2_protocol(REPO)

    assert [
        (item.family, item.quantile_cost_usd, item.episode_budget_usd)
        for item in protocol.teacher_policies
    ] == [
        ("covoting", "0.6196241", "0.69"),
        ("pairwise", "0.7215163", "0.80"),
    ]
    assert [item.successful_rows_over_budget for item in protocol.teacher_policies] == [2, 3]
    assert protocol.primary_teacher_reservation_usd == "93.60000000"
    assert protocol.tinker_policy.maximum_prefill_tokens == 63_488
    assert protocol.tinker_policy.per_turn_maximum_usd == "0.01533952"
    assert protocol.tinker_policy.primary_maximum_usd == "10.43087360"
    assert protocol.primary_experiment_debit_cap_usd == "104.83087360"
    assert PRIMARY_TINKER_MAXIMUM_USD == Decimal("10.43087360")
    assert PRIMARY_EXPERIMENT_DEBIT_CAP_USD == Decimal("104.83087360")


def test_protocol_is_deterministic_and_source_bound() -> None:
    first = build_gate2_v2_protocol(REPO)
    second = build_gate2_v2_protocol(REPO)

    assert first == second
    assert [item.source_sha256 for item in first.teacher_policies] == [
        "81970d0bfdf1d55a0f155f208b16bde19fe7bf88bfa072116f570fb689d0669b",
        "c3d12ee17ce75bbfce4ac161f180516815239ae9da08f333db2a2dd76a8e8f6e",
    ]
    assert len(first.record_sha256) == 64


def test_teacher_budget_uses_nearest_rank_decimal_and_upward_cent_rounding() -> None:
    policy = derive_teacher_budget(
        family="test",
        source_path="test.jsonl",
        source_sha256="a" * 64,
        successful_costs=(Decimal("0.10"), Decimal("0.20"), Decimal("0.30")),
        scheduled_positions=1,
    )

    assert policy.quantile_rank == 3
    assert policy.quantile_cost_usd == "0.30"
    assert policy.episode_budget_usd == "0.33"


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b'{"result_subtype":"failure","cost":0.1}\n',
        b'{"result_subtype":"success","cost":null}\n',
        b'{"result_subtype":"success","cost":"NaN"}\n',
        b'{"result_subtype":"success","cost":-1}\n',
    ],
)
def test_success_cost_parser_rejects_empty_or_ambiguous_evidence(payload: bytes) -> None:
    with pytest.raises(ValueError):
        parse_successful_costs(payload, source_path="test.jsonl")


def test_protocol_rejects_changed_historical_bytes(monkeypatch) -> None:
    import lab.qualification.u8b_gate2_v2_protocol as protocol_module

    changed = dict(protocol_module.TEACHER_SOURCE_SHA256)
    changed[protocol_module.COVOTING_SOURCE] = "0" * 64
    monkeypatch.setattr(protocol_module, "TEACHER_SOURCE_SHA256", changed)

    with pytest.raises(ValueError, match="differs from pinned V2 teacher evidence"):
        protocol_module.build_gate2_v2_protocol(REPO)


def test_protocol_contracts_keep_denominator_corpus_claims_and_accounting_separate() -> None:
    protocol = build_gate2_v2_protocol(REPO)

    assert protocol.outcome_contract.primary_positions == 162
    assert protocol.outcome_contract.model_owned_failures_count_in_primary
    assert protocol.outcome_contract.apparatus_failures_terminate_run
    assert protocol.corpus_contract.admission_changes_primary_result is False
    assert protocol.corpus_contract.partial_corpus_training_eligible is False
    assert protocol.claim_contract.admitted_subset_performance_permitted is False
    assert protocol.accounting_contract.controlling_basis == "conservative_experiment_debit"
    assert protocol.accounting_contract.bases == (
        "provider_billed_cash",
        "conservative_experiment_debit",
        "diagnostic_token_priced_usage",
    )


def test_protocol_model_rejects_accounting_alias_or_cost_mutation() -> None:
    protocol = build_gate2_v2_protocol(REPO)
    payload = protocol.model_dump(mode="python")
    payload["accounting_contract"] = {
        **payload["accounting_contract"],
        "bases": (
            "provider_billed_cash",
            "provider_billed_cash",
            "diagnostic_token_priced_usage",
        ),
    }
    with pytest.raises(ValidationError):
        type(protocol)(**payload)

    payload = protocol.model_dump(mode="python")
    payload["primary_experiment_debit_cap_usd"] = "104.83087359"
    with pytest.raises(ValidationError):
        type(protocol)(**payload)
