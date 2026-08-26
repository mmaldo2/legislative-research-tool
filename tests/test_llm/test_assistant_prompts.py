"""Contract assertions shared by the production assistant prompts."""

import pytest

from src.llm.prompts.research_assistant_v1 import SYSTEM_PROMPT
from src.llm.prompts.workspace_assistant_v1 import SYSTEM_PROMPT_TEMPLATE


@pytest.mark.parametrize("prompt", [SYSTEM_PROMPT, SYSTEM_PROMPT_TEMPLATE])
def test_member_lookup_contract_is_explicit(prompt: str) -> None:
    assert "find_people" in prompt
    assert "get_person_by_id" in prompt
    assert "ID-looking member reference" in prompt
    assert "status=not_found" in prompt
    assert "requested valid scope" in prompt
    assert "an error or an empty find_people result does not" in prompt
