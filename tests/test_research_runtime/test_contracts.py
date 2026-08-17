import json

import pytest

from src.research_runtime.contracts import (
    ApparatusFailure,
    FailureKind,
    ResearchRequest,
    ResearchRunResult,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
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
    assert left.fingerprint != left.model_copy(update={"model": "openai:gpt-5.4"}).fingerprint
    assert left.fingerprint != left.model_copy(update={"provider": "hosted"}).fingerprint
    assert (
        left.fingerprint
        != left.model_copy(update={"endpoint": "http://localhost:11434/v1"}).fingerprint
    )
    assert left.fingerprint != left.model_copy(update={"model_digest": "b" * 64}).fingerprint
    assert len(left.fingerprint) == 64
    json.dumps(left.model_dump(mode="json"))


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
