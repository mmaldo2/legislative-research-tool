"""Round-5 D6 tool: get_member_vote_positions (compact 2-col member record for multi-member
comparisons — pairwise/covoting on a 64K trainee window).

Hermetic: the pure encoder + registration surfaces (handler registry, RESEARCH_TOOLS schema,
MCP exposure). The grounding-parser round-trip test lands WITH the REV 5.0 bump commit (the
parser entry is contract-hashed grounding.py content); TEMPLATE_TOOLS wiring lands with the
pairwise lift-variant regeneration. Format frozen against the D6 measurement:
lab/runs/round5_pairwise_payload_budget.json (12,172 tok/full-attendance member, 2P+ctx+reserve
= 27,666 <= 58,982)."""

import json


def test_encoder_pure_roundtrip():
    from src.api.chat import _encode_position_records

    rows = [
        ("us-house-118-2023-0001", "yea"),
        ("us-house-118-2023-0002", "nay"),
        ("us-house-118-2023-0003", "not_voting"),
    ]
    payload = json.loads(_encode_position_records("P1", "118", "house", rows))
    assert payload["count"] == 3
    legend, out_rows = payload["legend"], payload["rows"]
    assert legend["columns"] == ["vote_event_id_suffix", "option_idx"]
    decoded = [(legend["id_prefix"] + suffix, legend["options"][o]) for suffix, o in out_rows]
    assert decoded == rows


def test_encoder_single_row_has_no_prefix_surprise():
    from src.api.chat import _encode_position_records

    payload = json.loads(
        _encode_position_records("P1", "118", "house", [("us-house-118-2023-0001", "yea")])
    )
    assert payload["legend"]["id_prefix"] == ""  # single id -> no factoring, full id in the row
    assert payload["rows"] == [["us-house-118-2023-0001", 0]]


def test_registered_everywhere():
    """Handler registry + product schema + MCP exposure (automatic via RESEARCH_TOOLS —
    assert, don't build)."""
    from src.api.chat import _TOOL_HANDLERS
    from src.llm.tools import RESEARCH_TOOLS

    assert "get_member_vote_positions" in _TOOL_HANDLERS
    tool = next(t for t in RESEARCH_TOOLS if t["name"] == "get_member_vote_positions")
    assert set(tool["input_schema"]["required"]) == {"person_id", "congress", "chamber"}
    assert "columnar" in tool["description"]  # the agent is told how to decode

    from src.mcp import server as mcp_server

    assert any(
        t["name"] == "get_member_vote_positions"
        for t in getattr(mcp_server, "RESEARCH_TOOLS", RESEARCH_TOOLS)
    )

    from lab.solvers import research_tool_for

    assert research_tool_for("get_member_vote_positions")["name"] == "get_member_vote_positions"
