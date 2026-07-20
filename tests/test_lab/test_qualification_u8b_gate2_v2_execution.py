import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.experiment_spec import RuntimeDependencyContract, RuntimeDependencyPin
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution
from lab.qualification.u8b_gate2_v2_execution import (
    PRIMARY_EXPERIMENT_DEBIT_CAP,
    PRIMARY_GRANT_PATH,
    PRIMARY_PROPOSAL_PATH,
    SUPERSEDED_PRIMARY_PROPOSAL_PATH,
    SUPERSEDED_PRIMARY_PROPOSAL_RECORD_SHA256,
    TRANSMISSION_CATEGORIES,
    Gate2V2ProviderGuard,
    build_execution_grant,
    create_primary_execution_proposal,
    create_reserve_execution_proposal,
    verify_grant_matches_proposal,
)


def _runtime() -> RuntimeDependencyContract:
    pin = RuntimeDependencyPin(path="lab/example.py", sha256="1" * 64, size_bytes=10)
    from lab.qualification.canonical import sha256_digest

    return RuntimeDependencyContract(
        implementation_commit_sha="1" * 40,
        implementation_tree_sha="2" * 40,
        dependencies=(pin,),
        dependency_set_sha256=sha256_digest((pin,)),
    )


def _distributions() -> tuple[RuntimeDistribution, ...]:
    return tuple(
        RuntimeDistribution(
            name=name,
            version="1.0",
            record_sha256="3" * 64,
            installed_files_sha256=f"{index + 4:x}" * 64,
            installed_file_count=1,
        )
        for index, name in enumerate(
            ("claude-agent-sdk", "tinker", "tinker-cookbook", "tokenizers", "transformers")
        )
    )


def _proposal():
    return create_primary_execution_proposal(
        protocol_record_sha256="a" * 64,
        primary_schedule_sha256="b" * 64,
        reserve_order_sha256="c" * 64,
        implementation=_runtime(),
        runtime_distributions=_distributions(),
    )


def test_reviewed_proposal_revision_has_new_append_only_paths() -> None:
    assert PRIMARY_PROPOSAL_PATH != SUPERSEDED_PRIMARY_PROPOSAL_PATH
    assert PRIMARY_PROPOSAL_PATH.name.endswith("_v2.json")
    assert PRIMARY_GRANT_PATH.name.endswith("_v2.json")
    assert SUPERSEDED_PRIMARY_PROPOSAL_RECORD_SHA256 == (
        "d787ca8c49c07b6da0b0bfab49137e9e3a66b357f70d38d00ec56e320119a93c"
    )


def test_primary_proposal_binds_exact_budget_schedule_runtime_and_transmission() -> None:
    proposal = _proposal()

    assert proposal.primary_positions == 162
    assert proposal.family_episode_budgets_usd == {"covoting": "0.69", "pairwise": "0.80"}
    assert proposal.tinker_maximum_prefill_tokens == 63_488
    assert proposal.tinker_primary_maximum_usd == "10.43087360"
    assert proposal.retained_liability_usd == "0.80000000"
    assert proposal.experiment_debit_cap_usd == PRIMARY_EXPERIMENT_DEBIT_CAP
    assert proposal.transmission_categories == TRANSMISSION_CATEGORIES
    assert proposal.provider_calls == 0
    assert proposal.execution_authorized is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("experiment_debit_cap_usd", "104.82087360"),
        ("tinker_maximum_prefill_tokens", 63_487),
        ("tinker_maximum_turns", 19),
        ("retained_liability_usd", "0"),
        ("family_episode_budgets_usd", {"covoting": "0.68", "pairwise": "0.80"}),
    ],
)
def test_primary_proposal_rejects_underfunding_or_policy_drift(field, value) -> None:
    payload = _proposal().model_dump(mode="python")
    payload[field] = value

    with pytest.raises(ValidationError):
        type(_proposal()).model_validate(payload)


def test_proposal_and_grant_reject_credential_shaped_fields() -> None:
    proposal_payload = _proposal().model_dump(mode="python")
    proposal_payload["authorization_header"] = "Bearer sentinel-proposal-secret"
    with pytest.raises(ValidationError):
        type(_proposal()).model_validate(proposal_payload)

    grant = build_execution_grant(_proposal())
    grant_payload = grant.model_dump(mode="python")
    grant_payload["api_key"] = "sentinel-grant-secret"
    with pytest.raises(ValidationError):
        type(grant).model_validate(grant_payload)

    assert b"sentinel" not in canonical_json_bytes(_proposal())
    assert b"sentinel" not in canonical_json_bytes(grant)


def test_grant_must_quote_every_permission_bearing_proposal_field() -> None:
    proposal = _proposal()
    grant = build_execution_grant(proposal)
    verify_grant_matches_proposal(proposal, grant)

    payload = grant.model_dump(mode="python")
    payload["schedule_sha256"] = "d" * 64
    payload["record_sha256"] = "0" * 64
    from lab.qualification.canonical import sha256_digest

    payload["record_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "record_sha256"}
    )
    mismatched = type(grant).model_validate(payload)
    with pytest.raises(ValueError, match="grant differs"):
        verify_grant_matches_proposal(proposal, mismatched)


def test_reserve_proposal_requires_exact_frozen_prefix_and_primary_closure() -> None:
    proposal = create_reserve_execution_proposal(
        protocol_record_sha256="a" * 64,
        primary_closure_sha256="9" * 64,
        primary_schedule_sha256="b" * 64,
        reserve_order_sha256="c" * 64,
        frozen_reserve_candidate_ids=("1" * 64, "2" * 64, "3" * 64),
        reserve_prefix_candidate_ids=("1" * 64, "2" * 64),
        already_consumed_debit_usd="100.00",
        incremental_debit_cap_usd="1.60",
        implementation=_runtime(),
        runtime_distributions=_distributions(),
    )
    assert proposal.reserve_prefix_candidate_ids == ("1" * 64, "2" * 64)
    assert proposal.claim == "corpus_only"

    with pytest.raises(ValueError, match="prefix"):
        create_reserve_execution_proposal(
            protocol_record_sha256="a" * 64,
            primary_closure_sha256="9" * 64,
            primary_schedule_sha256="b" * 64,
            reserve_order_sha256="c" * 64,
            frozen_reserve_candidate_ids=("1" * 64, "2" * 64, "3" * 64),
            reserve_prefix_candidate_ids=("2" * 64,),
            already_consumed_debit_usd="100.00",
            incremental_debit_cap_usd="0.80",
            implementation=_runtime(),
            runtime_distributions=_distributions(),
        )


def test_provider_factory_is_unreachable_until_preflight_succeeds(monkeypatch) -> None:
    order: list[str] = []
    proposal = _proposal()
    grant = build_execution_grant(proposal)

    def denied() -> None:
        order.append("guard")
        raise RuntimeError("tracked worktree moved")

    guard = Gate2V2ProviderGuard.for_testing(proposal, grant, preflight=denied)

    def provider() -> object:
        order.append("provider")
        return object()

    with pytest.raises(RuntimeError, match="worktree"):
        guard.construct_provider(provider)
    assert order == ["guard"]

    order.clear()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sentinel-environment-secret")

    def allowed() -> None:
        order.append("guard")

    guard = Gate2V2ProviderGuard.for_testing(proposal, grant, preflight=allowed)
    resolved = guard.construct_provider(
        lambda: order.append("credential-resolved") or "sentinel-environment-secret"
    )
    assert resolved == "sentinel-environment-secret"
    assert order == ["guard", "credential-resolved"]


def test_missing_grant_denies_before_provider_factory() -> None:
    calls: list[str] = []
    guard = Gate2V2ProviderGuard.for_testing(_proposal(), None, preflight=lambda: None)

    with pytest.raises(RuntimeError, match="grant"):
        guard.construct_provider(lambda: calls.append("provider"))
    assert calls == []
