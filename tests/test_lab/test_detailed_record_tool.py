"""Round 2R T0 tool: get_member_voting_record_detailed (bulk per-event evidence).

Hermetic: the pure columnar encoder + registration surfaces (handler registry, RESEARCH_TOOLS
schema, MCP exposure, lab TEMPLATE_TOOLS pre-registration) + the encoder<->grounding-parser
round-trip on the genuine captured payload."""

import json
from pathlib import Path

FX = Path(__file__).parent / "fixtures" / "grounding"


def test_encoder_pure_roundtrip():
    from src.api.chat import _encode_detailed_records

    rows = [
        ("us-house-118-2023-0001", "yea", "Passed", 220, 210, "On Passage"),
        ("us-house-118-2023-0002", "nay", "Failed", 200, 230, "On Agreeing to the Amendment"),
        ("us-house-118-2023-0003", "not_voting", "Agreed to", 217, 216, None),  # NULL motion
    ]
    payload = json.loads(_encode_detailed_records("P1", "118", "house", rows))
    assert payload["count"] == 3
    legend, out_rows = payload["legend"], payload["rows"]
    assert legend["columns"][0] == "vote_event_id_suffix"
    # decode and compare against the input (NULL motion_text encodes as "")
    decoded = [
        (
            legend["id_prefix"] + suffix,
            legend["options"][o],
            legend["results"][r],
            yes,
            no,
            legend["motions"][m],
        )
        for suffix, o, r, yes, no, m in out_rows
    ]
    assert decoded == [(a, b, c, d, e, f if f is not None else "") for a, b, c, d, e, f in rows]


def test_registered_everywhere():
    """Handler registry + product schema + MCP exposure (automatic via RESEARCH_TOOLS -- assert,
    don't build) + the lab E1 TEMPLATE_TOOLS pre-registration."""
    from src.api.chat import _TOOL_HANDLERS
    from src.llm.tools import RESEARCH_TOOLS

    assert "get_member_voting_record_detailed" in _TOOL_HANDLERS
    tool = next(t for t in RESEARCH_TOOLS if t["name"] == "get_member_voting_record_detailed")
    assert set(tool["input_schema"]["required"]) == {"person_id", "congress", "chamber"}
    assert "columnar" in tool["description"]  # the agent is told how to decode

    from src.mcp import server as mcp_server

    assert any(
        t["name"] == "get_member_voting_record_detailed"
        for t in getattr(mcp_server, "RESEARCH_TOOLS", RESEARCH_TOOLS)
    )

    from lab.solvers import TEMPLATE_TOOLS, research_tool_for

    assert TEMPLATE_TOOLS["lift.member_briefing5_118house"] == [
        "find_people",
        "get_member_voting_record_detailed",
    ]
    assert research_tool_for("get_member_voting_record_detailed")["name"] == (
        "get_member_voting_record_detailed"
    )


def test_encoder_output_is_grounding_evidence():
    """The genuine captured handler output parses through the grounding allowlist into full
    event-context records (the encoder and the parser agree on the shape by construction)."""
    from lab.grounding import records_from_trajectory

    step = json.loads((FX / "real_detailed_result.json").read_text(encoding="utf-8"))
    records = records_from_trajectory([step])
    assert len(records) == 1210  # full-attendance 118-House member
    r = records[0]
    assert r["person_id"] == "B001278" and r["result"] in ("Passed", "Failed", "Agreed to")
    assert isinstance(r["yes_count"], int) and isinstance(r["no_count"], int)
    assert r["vote_event_id"].startswith("us-house-118-")
