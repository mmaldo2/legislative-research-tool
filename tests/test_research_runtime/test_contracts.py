import hashlib
import json

import pytest

from src.research_runtime.contracts import (
    ApparatusFailure,
    DecodingConfig,
    FailureKind,
    RefusalEvidencePolicy,
    ResearchRequest,
    ResearchRunResult,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TerminalPhase,
)


def test_runtime_config_fingerprint_is_stable_and_semantic():
    left = RuntimeConfig(
        arm=RuntimeArm.DEEP_LEGISLATIVE,
        model="gpt-oss:20b",
        provider="local_openai_compatible",
        endpoint="http://127.0.0.1:11434/v1",
        model_digest="a" * 64,
        tool_names=("find_people", "get_member_vote_positions"),
        system_prompt="Use primary evidence.",
    )
    right = RuntimeConfig.model_validate(left.model_dump())

    assert left.fingerprint == right.fingerprint
    assert right.provider == "local_openai_compatible"
    assert right.endpoint == "http://127.0.0.1:11434/v1"
    assert right.model_digest == "a" * 64
    assert right.refusal_evidence_policy is RefusalEvidencePolicy.NONE
    assert left.fingerprint != left.model_copy(update={"model": "openai:gpt-5.4"}).fingerprint
    assert left.fingerprint != left.model_copy(update={"provider": "hosted"}).fingerprint
    assert (
        left.fingerprint
        != left.model_copy(update={"endpoint": "http://localhost:11434/v1"}).fingerprint
    )
    assert left.fingerprint != left.model_copy(update={"model_digest": "b" * 64}).fingerprint
    enforced = left.model_copy(
        update={"refusal_evidence_policy": RefusalEvidencePolicy.AUTHORITATIVE_PERSON_ID}
    )
    assert enforced.refusal_evidence_policy is RefusalEvidencePolicy.AUTHORITATIVE_PERSON_ID
    assert RuntimeConfig.model_validate(enforced.model_dump()) == enforced
    assert left.fingerprint != enforced.fingerprint
    assert len(left.fingerprint) == 64
    json.dumps(left.model_dump(mode="json"))


def test_decoding_config_is_typed_serializable_and_part_of_runtime_identity():
    decoding = DecodingConfig(temperature=0, top_p=1, top_k=None, seed=42)
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="legislative-qwen3.5:27b-q3-text-16k",
        provider="local_openai_compatible",
        endpoint="http://127.0.0.1:11434/v1",
        tool_names=("find_people",),
        system_prompt="Use primary evidence.",
        decoding=decoding,
    )

    assert config.model_dump(mode="json")["decoding"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": None,
        "seed": 42,
    }
    assert RuntimeConfig.model_validate(config.model_dump()) == config
    assert config.fingerprint != config.model_copy(update={"decoding": None}).fingerprint
    assert config.fingerprint != config.model_copy(update={"max_total_tokens": 4096}).fingerprint


@pytest.mark.parametrize(
    "decoding",
    [
        {"temperature": -0.1, "top_p": 1, "top_k": 1, "seed": 42},
        {"temperature": 0, "top_p": 0, "top_k": 1, "seed": 42},
        {"temperature": 0, "top_p": 1, "top_k": 0, "seed": 42},
        {"temperature": 0, "top_p": 1, "top_k": 1, "seed": -1},
        {"temperature": 0, "top_p": 1, "seed": 42},
        {"temperature": 0, "top_p": 1, "top_k": 1, "seed": 42, "extra": True},
    ],
)
def test_decoding_config_rejects_malformed_values(decoding: dict[str, object]):
    with pytest.raises(ValueError):
        DecodingConfig.model_validate(decoding)


def test_legacy_runtime_config_omits_opt_in_contracts_from_serialization():
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="legacy-model",
        tool_names=(),
        system_prompt="Legacy prompt.",
    )

    assert config.decoding is None
    payload = config.model_dump(mode="json")
    assert "decoding" not in payload
    assert "refusal_evidence_policy" not in payload
    assert "max_total_tokens" not in payload
    expected_fingerprint = hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode()
    ).hexdigest()
    assert config.fingerprint == expected_fingerprint


def test_failed_result_requires_typed_apparatus_failure():
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="openai:gpt-5.4",
        tool_names=(),
        system_prompt="Answer carefully.",
    )
    request = ResearchRequest(prompt="What happened?", thread_id="test-thread")

    with pytest.raises(ValueError, match="failure"):
        ResearchRunResult(
            status=RunStatus.APPARATUS_FAILURE,
            config=config,
            request=request,
        )

    result = ResearchRunResult(
        status=RunStatus.APPARATUS_FAILURE,
        config=config,
        request=request,
        failure=ApparatusFailure(kind=FailureKind.PROVIDER, message="provider unavailable"),
    )

    assert result.failure is not None
    assert result.failure.kind is FailureKind.PROVIDER


def test_result_rejects_terminal_phase_without_invocation():
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="openai:gpt-5.4",
        tool_names=(),
        system_prompt="Answer carefully.",
    )
    request = ResearchRequest(prompt="What happened?", thread_id="test-thread")

    with pytest.raises(ValueError, match="terminal phase"):
        ResearchRunResult(
            status=RunStatus.COMPLETED,
            config=config,
            request=request,
            terminal_phase=TerminalPhase.COMPLETED,
        )
