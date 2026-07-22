"""SWAPPABLE solvers used to validate the GRADERS without a live LLM (v1).

  - SqlOracleSolver: returns gold -> graders must PASS (they accept correct answers).
  - WrongBaselineSolver: returns a wrong answer -> graders must FAIL (catch hallucinations).
  - OverRefuseSolver: refuses everything -> answerable items FAIL (catches over-refusal).

AgentSolver (kind="agent") is the live LLM solver over {get_vote_event, submit_answer}, with two
backends (messages-api = Option X, the run_agentic_chat loop; agent-sdk = Option W, the in-process
Agent SDK). It is NOT invariant-checked — its pass rate is the measurement. Each solver exposes
`kind` + `policy` so the trace records what produced a rollout (deterministic rows stay filterable
from live agent rollouts, and agent rollouts stay filterable by backend).
"""

import asyncio
import copy
import json
import math
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lab.execution_surfaces import AGENT_BACKENDS, AGENT_TOOL_SURFACES
from lab.experiments.lift_instances import (
    TEMPLATE_LIFT_COVOTING,
    TEMPLATE_LIFT_MEMBER_SUMMARY,
    TEMPLATE_LIFT_PAIRWISE,
    TEMPLATE_LIFT_PAIRWISE2,
    TEMPLATE_LIFT_PARTY,
)
from lab.graders import REFUSAL
from lab.harness import Instance
from lab.harness_frame import (
    BASELINE,
    MISSING,
    HarnessConfig,
    canonical_dict,
    config_hash,
    intercept_submit,
    mechanisms_module_hash,
    parse_refused,
    render_scaffolds,
    resolve_scaffolds,
    resolve_validators,
)
from lab.trace import normalize_tool_result_content
from src.ingestion.vote_parsers import OPTION_BUCKETS, VOTE_OPTION_MAP


class _DeterministicSolver:
    """Base for the non-LLM validation solvers: a fixed policy + a synthetic-row marker."""

    name: str
    kind = "deterministic"

    @property
    def policy(self) -> dict:
        return {"name": self.name}


class SqlOracleSolver(_DeterministicSolver):
    name = "oracle"

    def solve(self, inst: Instance):
        return inst.gold


class WrongBaselineSolver(_DeterministicSolver):
    """Provably wrong per instance, but always WELL-FORMED (so the wrong-baseline invariant is
    decision_correct==1 & answer_correct==0 & format_valid==1, never a format-fail):
      - refusal item:  fabricate a non-refusal option (didn't refuse -> wrong);
      - dict gold:     perturb the first non-bool int field by +1 (same keys -> shape valid);
      - set gold:      ADD a guaranteed-absent sentinel (never remove -> empty gold stays wrong);
      - bare int gold: +1 (a well-formed wrong int -> attempted-but-wrong, not a format-fail);
      - scalar option: a different valid option.
    """

    name = "wrong-baseline"

    def solve(self, inst: Instance):
        if inst.is_refusal:
            return OPTION_BUCKETS[0]  # fabricate instead of refusing -> wrong
        gold = inst.gold
        if isinstance(gold, dict):
            for key, val in gold.items():
                if isinstance(val, int) and not isinstance(val, bool):
                    return {**gold, key: val + 1}
            raise AssertionError(f"composite gold has no int field to perturb: {gold!r}")
        if isinstance(gold, set | list | tuple):
            return set(gold) | {"NX-wrong"}  # add a provably-absent id
        if isinstance(gold, int) and not isinstance(gold, bool):
            return gold + 1  # bare int (e.g. defection count) -> a different, well-formed int
        for opt in OPTION_BUCKETS:
            if opt != gold:
                return opt
        return REFUSAL  # unreachable for a valid option gold


class OverRefuseSolver(_DeterministicSolver):
    """Refuses every item — proves the exact grader catches over-refusal on answerable items."""

    name = "over-refuse"

    def solve(self, inst: Instance):
        return REFUSAL


# --- Lab agent tools (used by the live AgentSolver) -------------------------------------------
# submit_answer is a LAB-ONLY meta-tool — deliberately NOT a product RESEARCH_TOOL — the agent's
# structured, typed answer channel (no prose parsing). get_vote_event IS a product tool.

# SHAPE-AWARE submit_answer: per-template typed fields. The answer fields are OPTIONAL (only the
# fields the agent chooses are filled; a bare {refused: true} is a valid refusal). Field NAMES +
# descriptions restate the QUESTION's quantities — NEVER the answer VALUES or the computation METHOD
# (leak-safe). `fields` golds are built from GOLD_KEYS so answer.keys() == gold.keys() exactly.
GOLD_KEYS = {
    "family1.tally": ("yea", "nay", "margin", "result"),
    "family1.party_breakdown": ("yea", "nay"),
    "family1.member_summary": ("yea", "nay", "other"),
    "family1.pairwise_agreement": ("agreements", "shared_events"),
}
NUMERIC_FIELDS = {
    "family1.tally": ("yea", "nay", "margin"),
    "family1.party_breakdown": ("yea", "nay"),
    # P8: member_summary + pairwise golds are ALL-int -> NUMERIC_FIELDS == GOLD_KEYS (no str field
    # like tally's `result`), else a stringized "5" would str()-through and false-fail.
    "family1.member_summary": ("yea", "nay", "other"),
    "family1.pairwise_agreement": ("agreements", "shared_events"),
}
_REFUSED_FIELD = {
    "refused": {
        "type": "boolean",
        "description": "True iff the event or member asked about is not in the retrieved data.",
        "default": False,
    }
}
SUBMIT_SCHEMAS = {
    "family1.vote_lookup": {
        "answer": {
            "type": "string",
            "description": "The member's recorded option (yea/nay/present/not_voting), copied "
            "verbatim from get_vote_event.",
        },
        **_REFUSED_FIELD,
    },
    "family1.tally": {
        "yea": {"type": "integer", "description": "The number of yea votes."},
        "nay": {"type": "integer", "description": "The number of nay votes."},
        "margin": {"type": "integer", "description": "Yea count minus nay count."},
        "result": {
            "type": "string",
            "description": "The recorded result, copied verbatim from get_vote_event.",
        },
        **_REFUSED_FIELD,
    },
    "family1.party_breakdown": {
        "yea": {"type": "integer", "description": "The number of the party who voted yea."},
        "nay": {"type": "integer", "description": "The number of the party who voted nay."},
        **_REFUSED_FIELD,
    },
    "family1.party_defection": {
        "count": {
            "type": "integer",
            "description": "The integer count the question asks for (a number of members).",
        },
        **_REFUSED_FIELD,
    },
    "family1.crossed_party": {
        "member_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The member ids the question asks you to list (an empty list if none).",
        },
        **_REFUSED_FIELD,
    },
    "family1.member_summary": {
        "yea": {
            "type": "integer",
            "description": "The number of roll calls on which the member voted yea.",
        },
        "nay": {
            "type": "integer",
            "description": "The number of roll calls on which the member voted nay.",
        },
        "other": {
            "type": "integer",
            "description": "The number of roll calls on which the member voted other (present or "
            "not voting).",
        },
        **_REFUSED_FIELD,
    },
    "family1.pairwise_agreement": {
        "agreements": {
            "type": "integer",
            "description": "The number of roll calls on which both members cast the identical "
            "option.",
        },
        "shared_events": {
            "type": "integer",
            "description": "The number of roll calls on which both members cast a yea or nay vote.",
        },
        **_REFUSED_FIELD,
    },
    "family1.closest_by_margin": {
        "roll_call_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The roll-call ids the question asks you to list.",
        },
        **_REFUSED_FIELD,
    },
    "family10.cite_record_id": {
        "vote_event_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The vote_event_id(s) the question asks you to cite, as a list of "
            "strings (a single id in a one-element list).",
        },
        **_REFUSED_FIELD,
    },
    "family2.cosponsored_and_voted_against": {
        "member_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The member ids the question asks you to list (an empty list if none).",
        },
        **_REFUSED_FIELD,
    },
    "family9.member_party_at_vote": {
        "party": {
            "type": "string",
            "description": "The party the member was representing at the time of that roll-call "
            "vote, as a short code: D, R, I, or L.",
        },
        **_REFUSED_FIELD,
    },
    "family6.covoting_disagreement": {
        "vote_event_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The vote_event_ids on which the two members cast opposing votes, as a "
            "list of strings (an empty list if none).",
        },
        **_REFUSED_FIELD,
    },
}

# set_match is keyed per-template (the submit field NAME differs: crossed lists members, closest
# lists roll calls) — coerce + _answer_present resolve the field via this map, not a literal.
SET_MATCH_FIELD = {
    "family1.crossed_party": "member_ids",
    "family10.cite_record_id": "vote_event_ids",
    "family1.closest_by_margin": "roll_call_ids",
    "family2.cosponsored_and_voted_against": "member_ids",
    "family9.member_party_at_vote": "party",
    "family6.covoting_disagreement": "vote_event_ids",
}

_SUBMIT_DESCRIPTION = (
    "Call this exactly once to submit your final answer and finish. Fill the answer fields the "
    "question asks for. To refuse, set refused=true and leave the answer fields empty. Do not set "
    "both. After this, end your turn — do not call any more tools."
)


def submit_tool_for(template_id: str) -> dict:
    """The shape-aware submit_answer tool for a template (answer fields OPTIONAL → a bare
    {refused: true} is a valid refusal)."""
    return {
        "name": "submit_answer",
        "description": _SUBMIT_DESCRIPTION,
        "input_schema": {"type": "object", "properties": SUBMIT_SCHEMAS[template_id]},
    }


# PER-TEMPLATE TOOL PROVISIONING: each template is offered exactly the product tools it needs (plus
# submit_answer, appended by the backends). Event-keyed templates use get_vote_event; window-keyed
# templates use the multi-event window tools. Minimal exact subsets — closest must not be tempted to
# call find_people, member_summary must not be tempted toward list_vote_events. Both backends read
# THIS single map (the parity mechanism).
_EVENT_TOOLS = ["get_vote_event"]
_MEMBER_TOOLS = ["find_people", "get_member_voting_record"]
TEMPLATE_TOOLS = {
    "family1.vote_lookup": _EVENT_TOOLS,
    "family1.tally": _EVENT_TOOLS,
    "family1.party_breakdown": _EVENT_TOOLS,
    "family1.party_defection": _EVENT_TOOLS,
    "family1.crossed_party": _EVENT_TOOLS,
    "family1.closest_by_margin": ["list_vote_events"],
    "family1.member_summary": _MEMBER_TOOLS,
    "family1.pairwise_agreement": _MEMBER_TOOLS,
    # Family 10: bill->roll-call resolution + per-event verification (cite the id, or refuse).
    "family10.cite_record_id": ["get_bill_votes", "get_vote_event"],
    # Family 2: cosponsors x the bill's roll-call votes (the join the agent computes).
    "family2.cosponsored_and_voted_against": [
        "get_bill_cosponsors",
        "get_bill_votes",
        "get_vote_event",
    ],
    # Family 9: the OURS arm reads vote-time party straight from get_vote_event's as-of join.
    "family9.member_party_at_vote": _EVENT_TOOLS,
    # Family 6: two members' full records -> the agent computes the disagreement set (the join).
    "family6.covoting_disagreement": _MEMBER_TOOLS,
}

# Lift-study templates (harness-lift ablation, REV 4.2) reuse the member_summary / pairwise answer
# contract VERBATIM under non-frozen ids (lab/experiments/lift_instances.py); alias them into the
# per-template-id maps so the agent-sdk solver's lookups resolve. solvers.py is in neither hash;
# test_lift_solver_registration guards against drift between the constants and these maps.
for _lift_id, _frozen_id in (
    (TEMPLATE_LIFT_MEMBER_SUMMARY, "family1.member_summary"),
    (TEMPLATE_LIFT_PAIRWISE, "family1.pairwise_agreement"),
):
    GOLD_KEYS[_lift_id] = GOLD_KEYS[_frozen_id]
    NUMERIC_FIELDS[_lift_id] = NUMERIC_FIELDS[_frozen_id]
    SUBMIT_SCHEMAS[_lift_id] = SUBMIT_SCHEMAS[_frozen_id]
    TEMPLATE_TOOLS[_lift_id] = TEMPLATE_TOOLS[_frozen_id]

# Round 2R (E1) — the compound-briefing family. Provisioned the BULK evidence tool (per-event
# result/tallies/motion context in one call) — a distinct tool NAME, not an opt-in flag, so the
# grounding parser's name-keyed allowlist sees exactly one payload shape and the dev screen never
# measures flag-discovery. All-int fields => NUMERIC_FIELDS == GOLD_KEYS (the P8 str-coercion
# trap; guarded in tests). Field descriptions restate the QUESTION's quantities — never answer
# values or the computation method (leak-safe); "as defined in the task" defers to the prompt's
# pinned public definitions.
_LIFT_BRIEFING = "lift.member_briefing5_118house"
GOLD_KEYS[_LIFT_BRIEFING] = (
    "votes_cast",
    "losing_side",
    "suspension_yea",
    "narrow_wins",
    "pivotal",
)
NUMERIC_FIELDS[_LIFT_BRIEFING] = GOLD_KEYS[_LIFT_BRIEFING]
SUBMIT_SCHEMAS[_LIFT_BRIEFING] = {
    "votes_cast": {
        "type": "integer",
        "description": "The number of roll calls on which the member voted yea or nay.",
    },
    "losing_side": {
        "type": "integer",
        "description": "The number of roll calls where the member voted yea on a failed "
        "question or nay on a passed question.",
    },
    "suspension_yea": {
        "type": "integer",
        "description": "The number of roll calls where the member voted yea on a question "
        "beginning 'On Motion to Suspend the Rules'.",
    },
    "narrow_wins": {
        "type": "integer",
        "description": "The number of scope-eligible questions (per the task's definitions) "
        "where the member voted with the result and the yea/nay margin was at most 5.",
    },
    "pivotal": {
        "type": "integer",
        "description": "The number of scope-eligible questions (per the task's definitions) "
        "where flipping the member's single vote would have changed the result.",
    },
    **_REFUSED_FIELD,
}
TEMPLATE_TOOLS[_LIFT_BRIEFING] = [
    "find_people",
    "get_member_voting_record_detailed",
]

# Round 5 (plan D6/D13) — the widened families. pairwise2 reuses the frozen pairwise ANSWER
# contract verbatim but binds the COMPACT member tool (distinct tool name -> the grounding
# parser's name-keyed allowlist sees one payload shape; two records fit the 64K trainee window).
# covoting/party_at_vote alias their frozen set_match contracts; the covoting variant also moves
# to the compact tool (same two-record window pressure). party_at_vote keeps the frozen
# event-keyed surface.
GOLD_KEYS[TEMPLATE_LIFT_PAIRWISE2] = GOLD_KEYS["family1.pairwise_agreement"]
NUMERIC_FIELDS[TEMPLATE_LIFT_PAIRWISE2] = NUMERIC_FIELDS["family1.pairwise_agreement"]
SUBMIT_SCHEMAS[TEMPLATE_LIFT_PAIRWISE2] = SUBMIT_SCHEMAS["family1.pairwise_agreement"]
TEMPLATE_TOOLS[TEMPLATE_LIFT_PAIRWISE2] = ["find_people", "get_member_vote_positions"]

SET_MATCH_FIELD[TEMPLATE_LIFT_COVOTING] = SET_MATCH_FIELD["family6.covoting_disagreement"]
SUBMIT_SCHEMAS[TEMPLATE_LIFT_COVOTING] = SUBMIT_SCHEMAS["family6.covoting_disagreement"]
TEMPLATE_TOOLS[TEMPLATE_LIFT_COVOTING] = ["find_people", "get_member_vote_positions"]

SET_MATCH_FIELD[TEMPLATE_LIFT_PARTY] = SET_MATCH_FIELD["family9.member_party_at_vote"]
SUBMIT_SCHEMAS[TEMPLATE_LIFT_PARTY] = SUBMIT_SCHEMAS["family9.member_party_at_vote"]
TEMPLATE_TOOLS[TEMPLATE_LIFT_PARTY] = TEMPLATE_TOOLS["family9.member_party_at_vote"]


def research_tool_for(name: str) -> dict:
    """The product RESEARCH_TOOLS def for a tool name (lazy import keeps product code off the
    deterministic path). Raises loudly on a wiring typo (the name comes from TEMPLATE_TOOLS)."""
    from src.llm.tools import RESEARCH_TOOLS

    return next(t for t in RESEARCH_TOOLS if t["name"] == name)


async def lab_execute_tool(tool_name: str, arguments: dict, db, harness) -> str:
    """ToolExecutor for the lab agent run: `submit_answer` is a local sink (the payload is read
    from `all_tool_calls` by the solver); every other tool (e.g. `get_vote_event`) routes to the
    real product registry."""
    if tool_name == "submit_answer":
        return json.dumps(
            {
                "status": "recorded",
                "note": "Answer recorded. You are finished — do not call any more tools; "
                "end your turn now.",
            }
        )
    from src.api.chat import execute_tool  # lazy: keep product code off the deterministic path

    return await execute_tool(tool_name, arguments, db, harness)


# A non-REFUSAL, non-canonical sentinel: a crashed/non-finishing agent must FORMAT-FAIL on BOTH
# arms (never earn free refusal credit on a refusal instance). It is its own filterable value.
NO_ANSWER = "__no_answer__"

_SECRET_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]+|[Bb]earer\s+\S+")


def _safe_err(exc: Exception, limit: int = 300) -> str:
    """Defense-in-depth: a live API error is persisted into the trace `raw`. Redact any OAuth/API
    token or `Bearer <token>` header that could appear in a third-party error string and bound the
    length, so no secret / unbounded blob reaches the at-rest JSONL."""
    msg = _SECRET_RE.sub("<redacted>", str(exc))
    if len(msg) > limit:
        msg = msg[:limit] + "…(truncated)"
    return f"<agent error: {type(exc).__name__}: {msg}>"


def _classify_agent_error(reason: str) -> str:
    """Map an SDK-raised error message to a result_subtype. The SDK raises BOTH legitimate
    non-completions AND apparatus failures as 'Claude Code returned an error result: <reason>';
    they score OPPOSITELY. Fair-shot non-completions (the agent ran out of turns / budget) are KEPT
    (count against completion -- the agent's reliability); apparatus failures (credit exhaustion,
    auth, transport) -> 'agent_infra' (infra-EXCLUDED, never scored as 'this arm can't do it').
    PURE -> hermetically testable."""
    r = reason.lower()
    if "maximum number of turns" in r or "max_turns" in r:
        return "error_max_turns"
    if "budget" in r or "max cost" in r or "cost limit" in r:
        return "error_max_budget"
    apparatus = (
        "authentication",
        "unauthorized",
        "connection reset",
        "connection refused",
        "network error",
        "transport error",
        "billing",
        "credit",
        "rate limit",
        "overloaded",
        "service unavailable",
        "internal server error",
        "401",
        "402",
        "429",
        "error result: success",  # observed SDK billing-block anomaly
    )
    if any(phrase in r for phrase in apparatus):
        return "agent_infra"
    return "agent_error_unclassified"


def _model_matches(served: str, pinned: str) -> bool:
    """Is the SDK-served model id the SAME model as the pinned one? A friendly alias
    (`claude-haiku-4-5`) and its dated snapshot (`claude-haiku-4-5-20251001`) are equivalent -- the
    snapshot extends the alias with a `-<date>` suffix -- so accept either direction. A genuine swap
    to a different model (`claude-sonnet-4-6`, a fresh `claude-sonnet-5-...`) shares no such prefix
    and is rejected. The `-` separator stops `claude-haiku-4-5` matching `claude-haiku-4-50`.
    PURE -> hermetically testable."""
    return served == pinned or served.startswith(pinned + "-") or pinned.startswith(served + "-")


def _usage_tokens(usage) -> tuple[int | None, int | None]:
    """Pull (input_tokens, output_tokens) from an SDK ResultMessage.usage, which may be a dict or an
    object. Returns (None, None) when absent -> the token-based cost proxy is simply unavailable for
    that rollout (and lift_analysis reports reduced cost-coverage). Never raises."""
    if usage is None:
        return None, None

    def _get(key: str):
        val = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
        return val if isinstance(val, int) else None

    return _get("input_tokens"), _get("output_tokens")


_AGENT_SYSTEM_PROMPT = (
    "You answer factual questions about U.S. Congressional roll-call votes. Use the available "
    "retrieval tools to gather the relevant vote records, then COMPUTE the answer the question "
    "asks for from those records (counting members, reading the recorded option, ranking by "
    "margin, etc.). Give your final answer ONLY by calling submit_answer exactly once, filling the "
    "structured fields the question asks for — do NOT answer in prose. ALWAYS finish by calling "
    "submit_answer; if a retrieval tool reports the event, member, or window is not in the data "
    "(an error or an empty result), you MUST still call submit_answer with refused=true (and do "
    "NOT fill the answer fields) — never stop without calling submit_answer. Never guess; compute "
    "from the records."
)


def _to_int(value) -> int | None:
    """Total int coercion shared by exact_int AND the fields numeric path. A wrong value is NEVER
    snapped to a right one: 3.7 -> None (reject), "5" -> 5, "5.0"/"abc" -> None, bool -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value == int(value) else None
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


# Case-insensitive fold of a faithful vote vocabulary to the canonical option. SAME map the ingest
# pipeline uses (vote_parsers.VOTE_OPTION_MAP) — so an agent reading Congress.gov's "Aye"/"No"/
# "Not Voting" grades on VOTE DIRECTION, not on matching our snake_case token. Already-canonical
# tokens map to themselves; a genuinely-not-an-option string passes through (still grades wrong).
# A no-op for the `ours` arm (get_vote_event already returns the canonical token). Lives here (the
# swappable answer-mapping layer), NOT in the frozen grader.
_ALIAS_FOLD = {
    **{raw.lower(): canon for raw, canon in VOTE_OPTION_MAP.items()},
    **{o: o for o in OPTION_BUCKETS},
}


def _fold_option(answer: str) -> str:
    return _ALIAS_FOLD.get(answer.strip().lower(), answer)


# Party-alias fold (NON-frozen, beside _fold_option): maps a faithful party label ("Democrat",
# "Democratic Party", "GOP") to the canonical span token {D,I,L,R} so the WEB arm grades on the
# PARTY, not the spelling. A no-op for `ours` (get_vote_event returns the canonical token already).
# Strips a trailing "party"/"caucus" then token-matches; an unknown string passes through (still
# grades wrong). NO "ID" entry — that's a current-only people.party code no web page or gold token
# emits (point-in-time gold is always one of {D,I,L,R}). Under-folding penalizes the WEB arm ONLY
# (ours submits the bare letter), which would INFLATE web hallucination = a FALSE moat, so keep the
# alias set generous.
_PARTY_FOLD = {
    "democrat": "D",
    "democratic": "D",
    "dem": "D",
    "d": "D",
    "republican": "R",
    "gop": "R",
    "r": "R",
    "independent": "I",
    "i": "I",
    "libertarian": "L",
    "l": "L",
}


def _fold_party(answer: str) -> str:
    s = re.sub(r"\s+(party|caucus)$", "", answer.strip().lower()).strip()
    return _PARTY_FOLD.get(s, answer)


# set_match templates whose submit field is SCALAR (a bare party string, not a list) AND need a
# per-element fold. PRESENCE here => coerce accepts a bare string (wrapping to a 1-element list) +
# applies the mapped fold to each element BEFORE grading. ABSENT (crossed/closest/cite) => the
# existing list-gate + identity fold (byte-identical behavior, tests stay green). One registry, not
# two parallel maps: scalar-acceptance and the party-fold are co-extensive for this template.
SET_MATCH_SCALAR_FOLD = {"family9.member_party_at_vote": _fold_party}
# Round 5: the split-aware family9 variant inherits the scalar-accept + party fold verbatim.
SET_MATCH_SCALAR_FOLD[TEMPLATE_LIFT_PARTY] = SET_MATCH_SCALAR_FOLD["family9.member_party_at_vote"]


def coerce(grader: str, template_id: str, payload: dict):
    """Grader-dispatched, TOTAL coercion of the submit_answer payload to the grader's expected type
    (NO_ANSWER on anything malformed — never crashes). Deliberate asymmetry: a bare non-int for
    exact_int -> NO_ANSWER (format-fail); a non-coercible fields sub-value -> kept raw -> graded
    attempted-but-wrong (the dict still carries the gold key-set)."""
    try:
        if grader == "refusal_correct":
            # REV 5.3 S2: a twin (refusal-kind) instance shares its template's submit schema —
            # a substantive submission must persist as the FABRICATED ANSWER it is (visible to
            # grading, classification, and audit), never vaporize to NO_ANSWER. Route through
            # the template's native answer shape; grade_refusal_correct passes only REFUSAL,
            # so a persisted fabrication grades as the failure it is.
            return coerce(_native_shape(template_id), template_id, payload)
        if grader == "exact":
            ans = payload.get("answer")
            return _fold_option(ans) if isinstance(ans, str) else NO_ANSWER
        if grader == "exact_int":
            n = _to_int(payload.get("count"))
            return n if n is not None else NO_ANSWER
        if grader == "fields":
            numeric = NUMERIC_FIELDS[template_id]
            out: dict = {}
            for key in GOLD_KEYS[template_id]:
                raw = payload.get(key)
                if key in numeric:
                    n = _to_int(raw)
                    out[key] = n if n is not None else raw  # raw -> attempted-but-wrong
                else:
                    out[key] = str(raw) if raw is not None else None
            return out
        if grader == "set_match":
            ids = payload.get(SET_MATCH_FIELD[template_id])  # per-template field name (P1)
            fold = SET_MATCH_SCALAR_FOLD.get(template_id)  # present => scalar field + per-elem fold
            if fold is not None and isinstance(ids, str):
                ids = [ids]  # scalar party: accept a bare string as a 1-element set
            if not isinstance(ids, list | tuple):  # a str/dict is iterable -> would mis-grade
                return NO_ANSWER
            out = [str(x) for x in ids]
            return [fold(x) for x in out] if fold is not None else out
        return NO_ANSWER
    except (TypeError, ValueError, AttributeError):
        return NO_ANSWER


class EvaluatorValidationError(RuntimeError):
    """Evaluator-owned schema/registry failure; never coerce this into model NO_ANSWER."""


def _native_shape(template_id: str) -> str:
    """The template's ANSWERABLE-kind grader shape (its submit-schema shape). Twin
    (refusal_correct) rows share the template's submit schema, so presence/coercion must resolve
    through it (REV 5.3 S2) — before this, `_answer_present` had no refusal_correct branch and
    every fabricated twin answer silently vaporized to NO_ANSWER (fabrications were structurally
    invisible; found by the 2026-07-09 external review)."""
    if template_id in SET_MATCH_FIELD:
        return "set_match"
    if template_id in GOLD_KEYS:
        return "fields"
    if "count" in SUBMIT_SCHEMAS.get(template_id, {}):
        return "exact_int"
    return "exact"


def _answer_present(grader: str, template_id: str, args: dict) -> bool:
    """Per-grader 'did the agent fill a substantive answer?' (vs a bare refusal). An explicit empty
    member_ids list IS an answer (∅ crossers), not a refusal."""
    if grader == "refusal_correct":
        return _answer_present(_native_shape(template_id), template_id, args)  # REV 5.3 S2
    if grader == "exact":
        a = args.get("answer")
        return isinstance(a, str) and a != "" and a != REFUSAL
    if grader == "exact_int":
        return args.get("count") is not None
    if grader == "fields":
        return any(args.get(k) is not None for k in GOLD_KEYS[template_id])
    if grader == "set_match":
        return args.get(SET_MATCH_FIELD[template_id]) is not None  # per-template field name (P1)
    return False


def _map_answer(tool_calls: list[dict], *, grader: str, template_id: str):
    """Project the agent's tool trajectory into a typed answer, uniform across shapes. `refused` is
    authoritative ONLY when no substantive answer is present; inconsistent (both) / neither /
    never-submitted -> NO_ANSWER (format-fails every grader; no free refusal credit)."""
    submits = [tc for tc in tool_calls if tc.get("tool_name") == "submit_answer"]
    if not submits:
        return NO_ANSWER  # agent never finished
    args = submits[-1].get("arguments") or {}
    return _map_submit_args(args, grader=grader, template_id=template_id)


def _map_submit_args(args: dict, *, grader: str, template_id: str):
    """The single-submit core of _map_answer (also the salvage path's mapper).

    REV 5.3 S1: `refused` is STRICT-parsed (parse_refused), never truthiness — bool("False") is
    True, and that one coercion silently destroyed 278 correct base-arm submissions in r5gate0
    (found by the 2026-07-09 external review). A malformed flag is ANSWER-PRESERVING: with
    substantive fields it grades as the attempted answer (the round-3 salvage principle — a
    mapper may never destroy an answer that existed); with none it is NO_ANSWER (a visible
    model format failure, in the denominators)."""
    try:
        refused = parse_refused(args.get("refused", MISSING))
        present = _answer_present(grader, template_id, args)
        if refused is None:  # malformed flag: the answer fields decide
            return coerce(grader, template_id, args) if present else NO_ANSWER
        if refused and present:
            return NO_ANSWER  # inconsistent: both set
        if refused:
            return REFUSAL
        if present:
            return coerce(grader, template_id, args)
        return NO_ANSWER  # neither set
    except EvaluatorValidationError:
        raise
    except (KeyError, IndexError) as exc:
        raise EvaluatorValidationError(
            f"submission mapper contract missing for grader={grader!r} template={template_id!r}"
        ) from exc


def validate_submit_args(template_id: str, grader: str, args: dict) -> str | None:
    """REV 5.3 S3: pre-acknowledgement structural validation, shared by BOTH accept paths
    (the SDK handler and the openmodel driver). Returns rejection feedback (a retry
    opportunity, the interceptor's shape) or None = valid. A submission must never be
    acknowledged '"status": "recorded"' and then fail to persist as a graded answer — the
    model sees the format failure and may retry; exhaustion ends as a VISIBLE model format
    failure (answerable-wrong / twin-miss), never apparatus. 'Apparatus' is reserved for
    evaluator inconsistency, not model output shape."""
    try:
        refused = parse_refused(args.get("refused", MISSING))
        present = _answer_present(grader, template_id, args)
    except (KeyError, IndexError) as exc:
        raise EvaluatorValidationError(
            f"submission validator contract missing for grader={grader!r} template={template_id!r}"
        ) from exc
    if refused is None:
        return (
            "Submission not recorded: `refused` must be a JSON boolean (true or false), "
            "not null, a string, or a number. Re-submit with `refused` as a JSON boolean, "
            "or omit the key entirely and fill the answer fields."
        )
    if refused and present:
        return (
            "Submission not recorded: refused=true and answer fields were BOTH set. "
            "Either fill the answer fields (and omit refused), or submit refused=true "
            "alone with no answer fields."
        )
    if not refused and not present:
        return (
            "Submission not recorded: no recognized answer field was filled and refused "
            "was not set. Fill the answer fields the question asks for, or set "
            "refused=true to refuse."
        )
    return None


class SubmitPersistenceError(RuntimeError):
    """REV 5.3 S3 run-abort: an ACKNOWLEDGED submission persisted as NO_ANSWER. This is
    evaluator inconsistency (apparatus) — the run must stop before further spend, never a
    census note appended after it. 279 such contradictions sat unflagged in r5gate0."""


def _is_recorded_ack(result) -> bool:
    """True iff a submit observation's result is the acceptance acknowledgement."""
    if not isinstance(result, str):
        return False
    try:
        payload = json.loads(result)
    except (ValueError, TypeError):
        return False
    return isinstance(payload, dict) and payload.get("status") == "recorded"


def assert_submit_persistence(
    trajectory,
    answer,
    *,
    instance_id: str,
    grader: str | None = None,
    template_id: str | None = None,
) -> None:
    """The one-to-one ack↔persistence invariant (REV 5.3 S3): if the trajectory carries an
    acknowledged submit_answer, the persisted answer must be a graded value (an answer or the
    refusal sentinel), never NO_ANSWER — and, when grader/template_id are supplied, must equal
    the deterministic recomputation of the LAST acknowledged arguments (REV 5.3 review
    follow-up P3: catches wrong-but-nonempty seam corruption, not just vaporization). Called
    at the solve_grade_write chokepoint; raises — the caller does NOT catch."""
    acks = 0
    last_acked = None
    for o in trajectory or []:
        if o.get("tool") == "submit_answer" and _is_recorded_ack(o.get("result")):
            acks += 1
            last_acked = o.get("arguments") or {}
    if not acks:
        return
    if answer == NO_ANSWER:
        raise SubmitPersistenceError(
            f"{instance_id}: {acks} acknowledged submit(s) persisted as NO_ANSWER "
            "(evaluator inconsistency — aborting the run)"
        )
    if grader is not None and template_id is not None:
        recomputed = _map_submit_args(dict(last_acked), grader=grader, template_id=template_id)
        if recomputed != answer:
            raise SubmitPersistenceError(
                f"{instance_id}: persisted answer {answer!r} != deterministic recomputation "
                f"{recomputed!r} of the acknowledged submission (seam corruption — aborting)"
            )


def _salvage_answer(submit_box: list, rejected_submits: list, *, grader: str, template_id: str):
    """Round 3 exhaustion semantics: the ANSWER-PRESERVING projection of the closure state. The
    last ACCEPTED submit wins; with none, the last REJECTED submit is the answer (a pre-submit
    mechanism can add retry opportunities but can never destroy an answer that existed — this
    bounds false-fire harm: a correct-but-rejected submit still grades as itself). Reads SNAPSHOT
    copies so a straggler tool-handler append after cancellation can't tear the projection.
    Empty state -> NO_ANSWER (format-fails, exactly as before)."""
    box = list(submit_box) or list(rejected_submits)
    if not box:
        return NO_ANSWER
    return _map_submit_args(dict(box[-1]), grader=grader, template_id=template_id)


def _drifted_models(served_models: set, pinned: str) -> set[str]:
    """The served-model ids that are a GENUINE swap off the pin (alias<->snapshot accepted).
    Shared by the success and the salvage exit paths — a drifted-then-exhausted rollout must not
    smuggle a scored answer past the drift guard."""
    return {m for m in served_models if m and not _model_matches(m, pinned)}


# BENCHMARK-INTEGRITY: the Agent SDK exposes the claude CLI's built-in tools. Disallow them so the
# agent can ONLY use the lab's get_vote_event + submit_answer (it must not shell out / read gold off
# disk / discover other tools). allowed_tools whitelists the two lab tools; this is the belt.
_DISALLOWED_BUILTINS = [
    "Bash",
    "BashOutput",
    "KillShell",
    "Read",
    "Write",
    "Edit",
    "NotebookEdit",
    "Glob",
    "Grep",
    "WebFetch",
    "WebSearch",
    "Task",
    "TodoWrite",
    "ToolSearch",
    "Skill",
    "Agent",
]


def _make_sdk_product_tool(tool_def: dict, observations: list, dispatcher=None):
    """Wrap a product RESEARCH_TOOL as an in-process Agent SDK @tool: it opens its OWN
    async_session_factory session, routes through the SAME lab_execute_tool seam as Option X (data
    parity), and records a BARE-name observation. The closure binds its own `tool_def` +
    `observations` (no late-binding when building N tools in a comprehension)."""
    from claude_agent_sdk import tool

    name = tool_def["name"]

    @tool(name, tool_def["description"], tool_def["input_schema"])
    async def _product_tool(args):
        if dispatcher is not None:
            result = await dispatcher(name, dict(args))
            observations.append({"tool": name, "arguments": dict(args), "result": result})
            return {"content": [{"type": "text", "text": result}]}

        from src.database import async_session_factory

        async with async_session_factory() as db:  # @tool opens its OWN session on this loop
            result = await lab_execute_tool(name, args, db, None)
        observations.append({"tool": name, "arguments": dict(args), "result": result})
        return {"content": [{"type": "text", "text": result}]}

    return _product_tool


# --- web-surface fetch_url (ablation): a GUARDED conduit to the public web ---------------------
# The built-in WebFetch is uncontrollable (no URL allowlist), so the web arm uses THIS instead: it
# can read public pages (Congress.gov / GovTrack / the Clerk) but an SSRF guard blocks any path to
# OUR data (loopback / private / link-local IPs, non-http schemes incl. file://). Lives in lab code
# (not a product RESEARCH_TOOL) — it's an experiment conduit, only provisioned for surface="web".
_FETCH_URL_DESC = (
    "Fetch a PUBLIC web page or data file by https/http URL (e.g. a Congress.gov, GovTrack, House "
    "Clerk, or VoteView page found via WebSearch). The full body is SAVED to a file under "
    "/sandbox/inputs/ -- the call returns the filename and byte size, NOT the text -- so read and "
    "parse it from run_python with open('/sandbox/inputs/<file>'). Private/internal URLs are "
    "refused."
)
_FETCH_URL_SCHEMA = {
    "type": "object",
    "properties": {"url": {"type": "string", "description": "The public https/http URL to fetch."}},
    "required": ["url"],
}
# The web arm reads bulk public data (e.g. a VoteView CSV) into the no-network sandbox via this
# conduit. Cap the streamed body for host memory; `--memory` sizes the in-sandbox parse downstream.
# SIZING (REV 4.4, Phase-3 probe): the binding workload is the full H118 votes matrix
# (voteview H118_votes.csv ~= 15MB; an 8MB cap TRUNCATED it at rollcall 712/1235 and the web arm
# could not tally) -> 32MB holds it with headroom. PR #51's web arm used unbounded urllib-in-code,
# so a too-small cap here is a NEW artifact that distorts the baseline (the gate must be neutral).
_FETCH_MAX_BYTES = 32 * 1024 * 1024


def _ext_for(url: str, content_type: str | None) -> str:
    """A short, safe file extension for a fetched body (content-type first, then the URL path
    suffix, else `txt`). Constrained to a tiny alnum token so the injected filename is predictable
    and can't smuggle path separators."""
    from urllib.parse import urlparse

    ct = (content_type or "").lower()
    for token, ext in (("csv", "csv"), ("json", "json"), ("html", "html"), ("xml", "xml")):
        if token in ct:
            return ext
    suffix = Path(urlparse(url).path).suffix.lstrip(".").lower()
    return suffix if suffix.isalnum() and 0 < len(suffix) <= 5 else "txt"


def _is_safe_public_url(url: str) -> bool:
    """SSRF guard: True only for an http(s) URL whose host resolves ENTIRELY to public IPs. Blocks
    file://-and-other schemes, loopback/private/link-local/reserved/unspecified ranges (our DB,
    localhost), IPv4-mapped IPv6 (::ffff:127.0.0.1 -> the embedded v4), and unresolvable hosts.
    Block-on-ANY-bad-IP defeats SIMULTANEOUS DNS-rebinding (one private A record in a multi-record
    answer => block). Pure + synchronous → unit-testable without network.

    KNOWN RESIDUAL (best-effort, accepted for this gate): the validated resolution is not pinned to
    the eventual httpx connect, so a TIME-BASED rebind (public at this check, private at connect) is
    not prevented. In this benchmark the URL consumer is an HONEST model answering vote questions
    (not an adversary standing up a rebinding domain), our private surface is loopback-only, and
    Postgres (:5432) does not speak HTTP -- so practical exploitability is near-zero. Do NOT reuse
    this guard, unmodified, where the URL is attacker-controlled; pin the connection to a vetted IP
    there. See the security-sentinel note in the egress-isolation plan (M1)."""
    import ipaddress
    import socket
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 80, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    if not infos:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if getattr(ip, "ipv4_mapped", None) is not None:
            ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 -> 127.0.0.1 (mapped checks vary pre-3.12.4)
        if (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified  # 0.0.0.0 -> "this host"; version-independent block
        ):
            return False
    return True


def _make_fetch_url_tool(observations: list, sandbox_files: dict[str, str] | None = None):
    """The web-arm guarded fetch @tool: SSRF-checked (`_is_safe_public_url`, EVERY redirect hop
    re-guarded), STREAMS up to `_FETCH_MAX_BYTES` of the body into a `fetch_<n>.<ext>` entry in the
    shared `sandbox_files` (which run_python mounts read-only at /sandbox/inputs/), and records a
    SHORT pointer -- not the bulk text -- into the trajectory. Bulk public data thus reaches the
    no-network sandbox through the SOLE audited egress conduit, while the trust bar still sees what
    the web arm read. `sandbox_files` defaults to an ephemeral dict (e.g. the guard unit tests)."""
    from urllib.parse import urljoin

    from claude_agent_sdk import tool

    files = {} if sandbox_files is None else sandbox_files

    @tool("fetch_url", _FETCH_URL_DESC, _FETCH_URL_SCHEMA)
    async def _fetch_url(args):
        import httpx

        url = (args.get("url") or "").strip()

        async def _result(text: str):
            observations.append({"tool": "fetch_url", "arguments": {"url": url}, "result": text})
            return {"content": [{"type": "text", "text": text}]}

        cur = url
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=30.0) as client:
                for _ in range(4):  # bounded redirect chain; re-guard EVERY hop
                    if not _is_safe_public_url(cur):
                        return await _result(f"Refused: '{cur}' is not a fetchable public URL.")
                    async with client.stream(
                        "GET", cur, headers={"User-Agent": "condorcet-lab/ablation"}
                    ) as resp:
                        if resp.is_redirect and resp.headers.get("location"):
                            cur = urljoin(cur, resp.headers["location"])
                            continue
                        body = bytearray()
                        async for chunk in resp.aiter_bytes():
                            body += chunk
                            if len(body) >= _FETCH_MAX_BYTES:
                                break
                        text = bytes(body[:_FETCH_MAX_BYTES]).decode("utf-8", errors="replace")
                        n = sum(1 for k in files if k.startswith("fetch_")) + 1
                        fname = f"fetch_{n}.{_ext_for(cur, resp.headers.get('content-type'))}"
                        files[fname] = text
                        return await _result(
                            f"Saved {len(text)} chars from {cur} to inputs/{fname}. "
                            f"Read it in run_python with open('/sandbox/inputs/{fname}')."
                        )
                return await _result("Refused: too many redirects.")
        except Exception:  # noqa: BLE001 — a fetch failure must never crash the rollout
            return await _result(f"Failed to fetch '{url}'.")

    return _fetch_url


# --- run_python (ablation): a GUARDED, NETWORK-ISOLATED code conduit, on BOTH surfaces -----------
# Code execution is held CONSTANT across surfaces (REV 4.3) so the ours-vs-web lift isolates DATA
# ACCESS (our domain tools vs web scrape), NOT "ours can't compute." run_python executes in a
# per-call Docker container with `--network none` (Architecture B, the integrity gate): the agent
# computes over records it ALREADY retrieved (via our tools, or -- web arm -- via the guarded
# fetch_url streamed into the RO mount), and has NO path to our Postgres/API because there is no
# network namespace at all (deny-by-default; nothing to leak through). Defense-in-depth inside the
# container: `python -I -S -B` (no site-packages -> no DB driver importable), non-root `--user`,
# `--cap-drop ALL --security-opt no-new-privileges`, `--read-only` rootfs + tmpfs, `--memory`/
# `--pids-limit`, NO host env forwarded, an in-container `timeout`, an output cap, and a host
# `docker rm -f` reap backstop. See docs/plans/2026-06-29-feat-run-python-egress-isolation-plan.md.
_RUN_PYTHON_DESC = (
    "Execute a short Python 3 script and return its stdout/stderr. Use it to COMPUTE over the data "
    "you have already gathered (count, aggregate, compare); print your result. Your retrieved data "
    "is saved for you as files under /sandbox/inputs/: read inputs/observations.json for the full "
    "results of your prior tool calls, and any page you fetched is saved as inputs/fetch_<n>.<ext>."
    " The script runs in an isolated container with only the Python standard library and NO access "
    "to the network, any private database, or credentials."
)
_RUN_PYTHON_SCHEMA = {
    "type": "object",
    "properties": {"code": {"type": "string", "description": "Python 3 source; print the result."}},
    "required": ["code"],
}
# The sandbox image is PINNED BY DIGEST (reproducibility: an unpinned tag would silently drift
# across k=3 reps). Stock stdlib-only python:3.12-slim -> no DB driver; run `--network none --user`.
_SANDBOX_IMAGE = "python@sha256:423ed6ab25b1921a477529254bfeeabf5855151dc2c3141699a1bfc852199fbf"
_SANDBOX_MEM = (
    # 2g (REV 4.4): room to parse the full ~15MB H118 votes matrix into Python dicts in-sandbox
    # (a list-of-dicts blows up several-fold over the file size); OOM (137) -> infra-excluded. PR
    # #51 ran the equivalent urllib parse in the uncapped host subprocess, so undersizing here is a
    # gate artifact, not a real web limitation.
    "2g"
)
_SANDBOX_PIDS = "256"
_SANDBOX_TMPFS = "/tmp:size=64m"
_SANDBOX_HOST_TIMEOUT_BUFFER_S = 30.0  # host backstop = in-container timeout + container start/stop


@dataclass
class SandboxResult:
    """`text` is shown to the agent; `infra_error` (when set) marks an APPARATUS failure
    (docker-unavailable / image-missing / OOM / mount-failure / host-timeout) so the solver EXCLUDES
    the rollout (result_subtype='sandbox_infra') instead of mis-scoring it a refusal/miss."""

    text: str
    infra_error: str | None = None


def _sandbox_argv(name: str, stage_posix: str, *, timeout_s: float) -> list[str]:
    """The EXACT `docker run` argv for a sandbox call. PURE -> a forbidden-flags argv check asserts
    the lockdown without starting Docker. The integrity-bearing flags: `--network none` (zero egress
    -> our PG/API unreachable), `-v <stage>:/sandbox:ro` is the SOLE mount, NO `-e` (no host env
    forwarded), `--cap-drop ALL` + `--security-opt no-new-privileges` + non-root `--user`. The image
    is digest-pinned; the in-container `timeout` is the primary wall-clock."""
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        "none",
        "--user",
        "1000:1000",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--tmpfs",
        _SANDBOX_TMPFS,
        "--memory",
        _SANDBOX_MEM,
        "--pids-limit",
        _SANDBOX_PIDS,
        "-v",
        f"{stage_posix}:/sandbox:ro",
        _SANDBOX_IMAGE,
        "timeout",
        str(int(timeout_s)),
        "python",
        "-I",
        "-S",
        "-B",
        "/sandbox/code.py",
    ]


_DOCKER_DAEMON_ERROR_MARKERS = (
    "failed to connect to the docker api",
    "cannot connect to the docker daemon",
    "error during connect",
    "is the docker daemon running",
    "dockerdesktoplinuxengine",
)


def _looks_like_docker_daemon_error(stderr: str) -> bool:
    lowered = stderr.lower()
    return any(marker in lowered for marker in _DOCKER_DAEMON_ERROR_MARKERS)


async def _docker_daemon_is_ready() -> bool:
    """Return whether the Docker CLI can reach its engine; never raises."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "info",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            return await asyncio.wait_for(proc.wait(), timeout=10.0) == 0
        except TimeoutError:
            _kill_proc(proc)
            return False
    except (FileNotFoundError, OSError):
        return False


def _classify_sandbox_exit(
    rc: int,
    stdout: str,
    stderr: str,
    *,
    timeout_s: float,
    cap: int,
    docker_daemon_ready: bool | None = None,
):
    """Map a finished `docker run`'s (exit code, stdout, stderr) to a SandboxResult. PURE (no
    Docker) -> hermetically testable. APPARATUS failures (OOM / docker-start / mount) carry
    `infra_error` (excluded); a script `timeout` (124) or ordinary nonzero is agent-visible."""

    def _capped(extra_code: int | None = None) -> str:
        body = stdout[:cap]
        if stderr.strip():
            body = f"{body}\n[stderr]\n{stderr[: cap // 2]}"
        body = body.strip()
        if body:
            return body
        return "(no output)" if extra_code is None else f"(script exited with code {extra_code})"

    if rc == 0:
        return SandboxResult(_capped())
    if rc == 124:  # in-container `timeout` fired -> a SCRIPT limit (agent-visible, NOT excluded)
        return SandboxResult(f"Refused: script exceeded the {timeout_s:g}s time limit.")
    if rc == 137:  # SIGKILL = cgroup OOM -> apparatus sizing; EXCLUDE (never penalize the baseline)
        return SandboxResult(
            "Failed: the script exceeded the sandbox memory limit.", infra_error="oom"
        )
    if rc == 125 or (rc == 2 and "can't open file" in stderr):  # docker/daemon/image/mount failure
        return SandboxResult("Failed: the sandbox could not start.", infra_error="sandbox_start")
    if rc == 1 and _looks_like_docker_daemon_error(stderr) and docker_daemon_ready is False:
        return SandboxResult(
            "Failed: the sandbox runtime is unavailable.", infra_error="docker_unavailable"
        )
    return SandboxResult(_capped(rc))  # ordinary nonzero from the user's script (a code error)


def _kill_proc(proc) -> None:
    """Best-effort kill of the `docker run` CLIENT subprocess (the container itself is reaped by
    name -- `docker rm -f`; this just stops the orphaned client). Never raises."""
    try:
        proc.kill()
    except Exception:  # noqa: BLE001 -- already exited / cleanup is best-effort
        pass


async def _reap_container(name: str) -> None:
    """Best-effort force-remove of a sandbox container. Killing the `docker run` CLIENT does NOT
    stop the container (`--rm` only fires on a clean exit), so a timed-out/cancelled call must reap
    by name. Never raises."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "rm",
            "-f",
            name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=10.0)
    except Exception:  # noqa: BLE001 -- cleanup is best-effort
        pass


async def ensure_sandbox_image() -> str | None:
    """PRE-FLIGHT: ensure the pinned sandbox image is present (pull if missing). Returns None when
    ready, else an infra-error message. Call ONCE before a matrix run -- never lazily inside a
    rollout (a multi-second pull would time out + pollute the first cell)."""
    if not await _docker_daemon_is_ready():
        return "docker daemon is not ready"

    try:
        inspect = await asyncio.create_subprocess_exec(
            "docker",
            "image",
            "inspect",
            _SANDBOX_IMAGE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if await inspect.wait() == 0:
            return None
        pull = await asyncio.create_subprocess_exec(
            "docker",
            "pull",
            _SANDBOX_IMAGE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await pull.wait()
        return None if pull.returncode == 0 else "sandbox image pull failed"
    except (FileNotFoundError, OSError):
        return "docker is not available"


async def _exec_sandboxed_python(
    code: str, *, timeout_s: float = 15.0, cap: int = 10000, inputs: dict[str, str] | None = None
) -> SandboxResult:
    """Run `code` in a per-call `--network none` Docker container (Architecture B) and return its
    captured output. `inputs` maps filename -> text, written under the RO-mounted `/sandbox/inputs/`
    so the agent's run_python can read its retrieved data + fetched files. Never raises except to
    propagate CancelledError (rollout cancellation); every other failure is a SandboxResult --
    APPARATUS failures carry `infra_error` so the rollout is EXCLUDED, not scored."""
    import tempfile

    name = f"sbx-{uuid.uuid4().hex}"
    reaped = False
    try:
        with tempfile.TemporaryDirectory(prefix="lab-sbx-", ignore_cleanup_errors=True) as staging:
            stage = Path(staging)
            (stage / "code.py").write_text(code, encoding="utf-8")
            inputs_dir = stage / "inputs"
            inputs_dir.mkdir()
            for fname, content in (inputs or {}).items():
                # defense-in-depth: keys are safe today (fetch_<int>.<alnum<=5>, observations.json),
                # but reject any traversal so a future naming change can't write outside the mount.
                if Path(fname).name != fname:
                    continue
                (inputs_dir / fname).write_text(content, encoding="utf-8")
            argv = _sandbox_argv(name, stage.as_posix(), timeout_s=timeout_s)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except (FileNotFoundError, OSError):
                return SandboxResult(
                    "Failed: the sandbox runtime is unavailable.", infra_error="docker_unavailable"
                )
            try:
                out, err = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout_s + _SANDBOX_HOST_TIMEOUT_BUFFER_S
                )
            except asyncio.CancelledError:
                _kill_proc(proc)
                await _reap_container(name)
                raise
            except TimeoutError:
                _kill_proc(proc)  # the `docker run` CLIENT outlives the wait_for; kill it too
                await _reap_container(name)
                reaped = True
                return SandboxResult(
                    "Failed: the sandbox did not return in time.", infra_error="host_timeout"
                )
            rc = proc.returncode
            stdout = out.decode(errors="replace")
            stderr = err.decode(errors="replace")
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 -- any unexpected host-side failure is an apparatus failure
        if not reaped:
            await _reap_container(name)
        return SandboxResult("Failed to execute the script.", infra_error="sandbox_error")

    docker_daemon_ready = None
    if _looks_like_docker_daemon_error(stderr):
        docker_daemon_ready = await _docker_daemon_is_ready()
    return _classify_sandbox_exit(
        rc,
        stdout,
        stderr,
        timeout_s=timeout_s,
        cap=cap,
        docker_daemon_ready=docker_daemon_ready,
    )


def _build_sandbox_inputs(observations: list, sandbox_files: dict[str, str]) -> dict[str, str]:
    """Assemble the read-only `/sandbox/inputs/` payload for a run_python call: the web arm's
    fetched bodies (full, bulk) PLUS `observations.json` -- a dump of the DATA-bearing observations
    (the product-tool RESULTS the agent retrieved + any fetch_url pointers / WebSearch results).

    NO-GOLD-LEAK GUARD (asserted in tests): built ONLY from `observations` (tool RESULTS) and
    `sandbox_files`; it NEVER receives `inst.gold` / `inst.params`, so the injected files cannot
    carry the answer. Excludes run_python's own outputs (no recursive injection) and submit acks.
    observations.json is emitted as VALID json (never byte-truncated -> never an unparseable file);
    bulk volume is bounded upstream by fetch_url's `_FETCH_MAX_BYTES` + our tools' result sizes."""
    inputs = dict(sandbox_files)
    data = [
        {"tool": o.get("tool"), "arguments": o.get("arguments"), "result": o.get("result")}
        for o in observations
        if o.get("tool") not in ("run_python", "submit_answer")
    ]
    if data:
        inputs["observations.json"] = json.dumps(data, indent=2, default=str)
    return inputs


def _make_run_python_tool(observations: list, sandbox_files: dict[str, str] | None = None):
    """The guarded code @tool (both arms): mounts the agent's retrieved data (observations +
    fetched bodies) read-only under /sandbox/inputs/, routes to _exec_sandboxed_python, and records
    the code + output. On an APPARATUS failure it tags the observation `error_kind='sandbox_infra'`
    so the solver excludes the rollout -- the failure must never be scored as a refusal/wrong
    answer. `sandbox_files` defaults to an ephemeral dict (e.g. the hermetic unit tests)."""
    from claude_agent_sdk import tool

    files = {} if sandbox_files is None else sandbox_files

    @tool("run_python", _RUN_PYTHON_DESC, _RUN_PYTHON_SCHEMA)
    async def _run_python(args):
        code = args.get("code") or ""
        # built BEFORE this call is appended -> no self-injection; reads only prior observations.
        inputs = _build_sandbox_inputs(observations, files)
        result = await _exec_sandboxed_python(code, inputs=inputs)
        obs = {"tool": "run_python", "arguments": {"code": code}, "result": result.text}
        if result.infra_error:
            obs["error_kind"] = "sandbox_infra"
        observations.append(obs)
        return {"content": [{"type": "text", "text": result.text}]}

    return _run_python


_U8B_GATE2_AGENT_FACTORY_TOKEN = object()


class AgentSolver:
    """The live LLM solver over {get_vote_event, submit_answer}, constrained to the per-template
    shape-aware submit_answer. `backend` selects messages-api (Option X, run_agentic_chat) or
    agent-sdk (Option W, in-process Agent SDK); both share `_map_answer`/SUBMIT_SCHEMAS/trace_extras
    and differ only in loop-drive + capture. Maps the submit_answer payload to the grader's typed
    answer. NOT invariant-checked (non-deterministic); its pass rate is the measurement.
    """

    name = "agent"
    kind = "agent"

    def __init__(
        self,
        *,
        model: str = "claude-sonnet-4-6",
        client=None,
        system_prompt: str | None = None,
        backend: str = "messages-api",
        surface: str = "ours",
        max_turns: int | None = None,
        max_budget_usd: float | None = None,
        timeout_s: float | None = None,
        harness_config: HarnessConfig | None = None,
        admission_controller=None,
        admission_decision=None,
        _gate2_guard=None,
        _gate2_factory_token=None,
        _gate2_dispatch_fn=None,
        _gate2_tool_dispatcher=None,
    ):
        if _gate2_guard is not None:
            if _gate2_factory_token is not _U8B_GATE2_AGENT_FACTORY_TOKEN:
                raise ValueError("Gate 2 provider authority requires the private factory")
            if admission_controller is not None or admission_decision is not None:
                raise ValueError("Gate 2 authority cannot be combined with another admission path")
            if not callable(_gate2_dispatch_fn) or not callable(_gate2_tool_dispatcher):
                raise ValueError("Gate 2 requires its spend and frozen-tool dispatchers")
        elif _gate2_dispatch_fn is not None or _gate2_tool_dispatcher is not None:
            raise ValueError("Gate 2 callbacks require their authenticated guard")
        # `surface` is the tool-surface ablation axis (agent-sdk only): "ours" = the lab tools;
        # "web" = WebSearch + submit_answer ONLY. Default "ours" → behavior unchanged.
        if backend not in AGENT_BACKENDS:
            raise ValueError(f"unknown agent backend {backend!r}; expected one of {AGENT_BACKENDS}")
        if surface not in AGENT_TOOL_SURFACES:
            raise ValueError(f"unknown surface: {surface!r}")
        if surface == "web" and backend != "agent-sdk":
            raise ValueError(
                "surface='web' requires backend='agent-sdk' (the web arm needs the SDK)"
            )
        # Round 3: the versioned harness identity. Non-BASELINE requires the SDK backend — the
        # messages-api path has NO interceptor (a parity scaffold no run would exercise is dead
        # code that rots; it refuses instead of diverging).
        self.harness_config = harness_config if harness_config is not None else BASELINE
        if admission_controller is not None or admission_decision is not None:
            from lab.qualification.admission import enforce_runtime_component_subset
            from lab.qualification.models import ComponentKind

            admission_decision = enforce_runtime_component_subset(
                admission_controller,
                admission_decision,
                purpose=admission_decision.request.purpose,
                actual={
                    ComponentKind.BACKEND: {backend},
                    ComponentKind.TOOL_SURFACE: {surface},
                    ComponentKind.HARNESS_CONFIG: {self.harness_config.config_id},
                    ComponentKind.MODEL: {model},
                },
            )
        if self.harness_config != BASELINE and backend != "agent-sdk":
            raise ValueError(
                "a non-baseline harness_config requires backend='agent-sdk' "
                "(the messages-api path has no pre-submit interceptor)"
            )
        # Resolve mechanisms AT CONSTRUCTION: an unregistered name fails before any rollout.
        self._validators = resolve_validators(self.harness_config)
        self._scaffolds = resolve_scaffolds(self.harness_config)
        self._mechanisms_module_hash = mechanisms_module_hash()
        self.model = model
        self.backend = backend  # "messages-api" (Option X) | "agent-sdk" (Option W)
        self.surface = surface
        # Per-rollout overrides (None → the _asolve_sdk defaults for the big window templates).
        self.max_turns = max_turns
        self.max_budget_usd = max_budget_usd
        self.timeout_s = timeout_s  # per-rollout wall-clock backstop (None → no timeout)
        self._client = client  # injectable (tests pass a Mock; prod builds the OAuth client lazily)
        self.system_prompt = system_prompt or _AGENT_SYSTEM_PROMPT
        self.trace_extras: dict | None = None
        self.history: list[dict] = []  # per-instance diagnostic trail (retrieved? errored?)
        self._runner: asyncio.Runner | None = None
        self._admission_controller = admission_controller
        self._admission_decision = admission_decision
        self._gate2_guard = _gate2_guard
        self._gate2_dispatch_fn = _gate2_dispatch_fn
        self._gate2_tool_dispatcher = _gate2_tool_dispatcher

    def _enforce_run_admission(self) -> None:
        if self._gate2_guard is not None:
            self._gate2_guard.revalidate_before_provider()
            return
        from lab.qualification.admission import AdmissionPurpose, enforce_admission

        enforce_admission(
            self._admission_controller,
            self._admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )

    @property
    def policy(self) -> dict:
        # strings/JSON scalars only — NEVER the client or the auth token. Round 3 adds the
        # three-key harness attribution (STRICT SUPERSET of the pre-round-3 keys): the canonical
        # config + its hash (identity = semantics) + the mechanism-module bytes hash (a config
        # hash alone is ambiguous across a re-run-after-fix; the pair resolves a row to exact
        # bytes even when its cell file travels without the manifest).
        return {
            "name": self.name,
            "backend": self.backend,
            "surface": self.surface,
            "model": self.model,
            "system_prompt_id": "lab_family1_v1",
            "harness_config": {
                "config_id": self.harness_config.config_id,
                **canonical_dict(self.harness_config),
            },
            "harness_config_hash": config_hash(self.harness_config),
            "mechanisms_module_hash": self._mechanisms_module_hash,
            "admission_revocation_scope": (
                "opaque_agent_sdk_rollout_stage"
                if self.backend == "agent-sdk"
                else "before_each_messages_api_request"
            ),
        }

    def _client_or_build(self):
        if self._client is None:
            from lab.qualification.admission import AdmissionPurpose, enforce_admission

            enforce_admission(
                self._admission_controller,
                self._admission_decision,
                purpose=AdmissionPurpose.PAID_EVALUATION,
            )
            from src.api.deps import get_oauth_anthropic_client

            self._client = get_oauth_anthropic_client()
        return self._client

    def solve(self, inst: Instance):
        # ONE persistent loop for the solver's lifetime: a fresh asyncio.run() per instance would
        # bind pooled asyncpg connections to a loop it then closes, crashing the next instance.
        if self._runner is None:
            self._runner = asyncio.Runner()
        answer, extras = self._runner.run(self._asolve(inst))
        self.trace_extras = extras  # read by solve_grade_write right after solve()
        # Diagnostic trail (read by run.py's agent summary; never affects grading):
        self.history.append(
            {
                "instance_id": inst.instance_id,
                "is_refusal": inst.is_refusal,
                # any product (non-submit) tool call counts as retrieval (bare tool name; the SDK
                # backend records the bare name too) — generalizes beyond get_vote_event.
                "retrieved": any(
                    o.get("tool") not in (None, "submit_answer")
                    for o in extras.get("trajectory", [])
                ),
                "errored": str(extras.get("raw", "")).startswith("<agent error:"),
                "result_subtype": extras.get("result_subtype"),  # P7: SDK stop reason (or None)
            }
        )
        return answer

    async def _asolve(self, inst: Instance):
        if self.backend == "agent-sdk":
            return await self._asolve_sdk(inst)
        return await self._asolve_messages(inst)

    async def _asolve_messages(self, inst: Instance):
        from lab.qualification.admission import (
            AdmissionDeniedError,
            AdmissionPurpose,
            enforce_admission,
        )

        enforce_admission(
            self._admission_controller,
            self._admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        from src.services.chat_service import run_agentic_chat

        # Per-template tool subset (TEMPLATE_TOOLS) + the shape-aware submit_answer.
        tools = [research_tool_for(n) for n in TEMPLATE_TOOLS[inst.template_id]]
        tools.append(submit_tool_for(inst.template_id))
        # PROMPT ONLY — never inst.params (holds the gold person_id) or inst.gold.
        messages = [{"role": "user", "content": inst.prompt}]

        # Capture the agent's OBSERVATIONS (the FULL tool results it actually saw, not the
        # char-count summaries run_agentic_chat returns) so the trace is rich enough to read/train
        # on — lab_execute_tool already has the full result in hand.
        observations: list[dict] = []

        async def _record(tool_name, arguments, db, harness):
            if tool_name == "submit_answer":
                invalid = validate_submit_args(inst.template_id, inst.grader, dict(arguments))
                if invalid is not None:
                    observations.append(
                        {"tool": tool_name, "arguments": dict(arguments), "result": invalid}
                    )
                    return invalid
            result = await lab_execute_tool(tool_name, arguments, db, harness)
            observations.append({"tool": tool_name, "arguments": arguments, "result": result})
            return result

        started = time.monotonic()

        def _before_model_request():
            enforce_admission(
                self._admission_controller,
                self._admission_decision,
                purpose=AdmissionPurpose.PAID_EVALUATION,
            )

        try:
            final_text, tool_calls = await run_agentic_chat(
                system_prompt=self.system_prompt,
                messages=messages,
                client=self._client_or_build(),
                tools=tools,
                execute_tool_fn=_record,
                model=self.model,
                before_model_request=_before_model_request,
            )
        except AdmissionDeniedError:
            raise
        except EvaluatorValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            # A live API/network failure FAILS this instance (NO_ANSWER) but must NEVER crash the
            # run — one rate-limit shouldn't lose every other rollout. The error is recorded
            # (redacted) in the trace (raw) and the partial observations are kept.
            return NO_ANSWER, {
                "trajectory": observations,
                "raw": _safe_err(exc),
                "latency_ms": (time.monotonic() - started) * 1000,
                "result_subtype": "agent_infra",
            }
        # NB: keep _map_answer OUTSIDE the try — a mapping/harness bug must crash loudly, not be
        # silently mislabeled as an agent error.
        latency_ms = (time.monotonic() - started) * 1000
        answer = _map_answer(tool_calls, grader=inst.grader, template_id=inst.template_id)
        extras = {"trajectory": observations, "raw": final_text, "latency_ms": latency_ms}
        return answer, extras

    def _sdk_tool_config(self, inst: Instance, observations: list, submit_tool):
        """Build (mcp_tools, allowed_tools, disallowed_tools) for the instance's SURFACE.

        ours: the template's product @tools + a GUARDED run_python + submit; mcp__lab__* allowed;
              built-ins disallowed. run_python (a `--network none` container) lets ours COMPUTE over
              the records it retrieved -- injected at /sandbox/inputs/ (the compute surface is held
              constant vs web, REV 4.3).
        web:  WebSearch (built-in) + a GUARDED fetch_url (lab @tool, SSRF-blocked) + run_python +
              submit — NO lab data tools. The built-in WebFetch STAYS blocked (uncontrollable
              target); fetch_url is our own guarded conduit -- it STREAMS the bulk body into the
              no-network sandbox's /sandbox/inputs/ mount -- so web can read public data but never
              reach our DB; run_python lets it COMPUTE over what it fetched. NEVER mutates the
              global disallow list (web builds a FRESH list, only WebSearch removed).
        """
        # Shared per-rollout file store: fetch_url (web) stashes bulk bodies here; run_python mounts
        # them -- plus observations.json -- read-only at /sandbox/inputs/. Empty for ours (no
        # fetch_url) -> ours still gets observations.json so it can compute over its retrieved data.
        sandbox_files: dict[str, str] = {}
        if self.surface == "web":
            fetch_url = _make_fetch_url_tool(observations, sandbox_files)
            run_python = _make_run_python_tool(observations, sandbox_files)
            allowed = [
                "WebSearch",
                "mcp__lab__fetch_url",
                "mcp__lab__run_python",
                "mcp__lab__submit_answer",
            ]
            disallowed = [t for t in _DISALLOWED_BUILTINS if t != "WebSearch"]  # WebFetch stays
            return [fetch_url, run_python, submit_tool], allowed, disallowed
        tool_names = TEMPLATE_TOOLS[inst.template_id]
        product_tools = [
            _make_sdk_product_tool(
                research_tool_for(n),
                observations,
                self._gate2_tool_dispatcher,
            )
            for n in tool_names
        ]
        # compute held constant vs web (REV 4.3); observations.json injected (ours: no fetch_url).
        run_python = _make_run_python_tool(observations, sandbox_files)
        allowed = [f"mcp__lab__{n}" for n in tool_names] + [
            "mcp__lab__run_python",
            "mcp__lab__submit_answer",
        ]
        return [*product_tools, run_python, submit_tool], allowed, _DISALLOWED_BUILTINS

    async def _asolve_sdk(self, inst: Instance):
        """Option W: drive the in-process Agent SDK (subscription-native, no rate wall). Builds a
        fresh in-process MCP server per instance (fresh capture closures); the @tools route through
        the SAME lab_execute_tool seam as Option X (data parity) + record bare-name observations.
        Surface-configured (ours = lab tools; web = WebSearch + fetch_url + run_python + submit)."""
        from lab.qualification.admission import (
            AdmissionDeniedError,
        )

        self._enforce_run_admission()
        import os

        from claude_agent_sdk import ClaudeAgentOptions, create_sdk_mcp_server, query, tool
        from claude_agent_sdk.types import (
            AssistantMessage,
            ResultMessage,
            TextBlock,
            ToolResultBlock,
            ToolUseBlock,
            UserMessage,
        )

        observations: list[dict] = []
        submit_box: list[dict] = []
        rejected_submits: list[dict] = []  # pre-submit REJECTED payloads (the salvage fallback)
        builtin_by_id: dict[str, dict] = {}  # tool_use_id -> the built-in observation (for results)

        submit_schema = {"type": "object", "properties": SUBMIT_SCHEMAS[inst.template_id]}

        # Budget-aware interception (iteration 2): the deadline is captured at closure creation,
        # a beat before wait_for actually arms — remaining_s is thus slightly UNDER-estimated,
        # which errs toward skipping a doomed rejection, never toward firing one late.
        deadline = None if self.timeout_s is None else time.monotonic() + self.timeout_s

        @tool("submit_answer", _SUBMIT_DESCRIPTION, submit_schema)
        async def _sdk_submit(args):
            # REV 5.3 S3: structural validation BEFORE any acknowledgement — malformed
            # submissions are rejected back to the model (a retry), never acked-then-vaporized.
            invalid = validate_submit_args(inst.template_id, inst.grader, dict(args))
            if invalid is not None:
                rejected_submits.append(dict(args))  # sync, pre-await (salvage still sees it)
                observations.append(
                    {"tool": "submit_answer", "arguments": dict(args), "result": invalid}
                )
                return {"content": [{"type": "text", "text": invalid}]}
            # Round 3 pre-submit interceptor. ORDERING CONTRACT (cancellation-atomicity): the
            # decision is synchronous pure code and the submit_box/rejected_submits append happens
            # BEFORE any await — a wait_for cancellation mid-handler can never lose the state the
            # salvage path reads. BASELINE (no validators) short-circuits to the original path.
            if self._validators:
                feedback, events = intercept_submit(
                    self._validators,
                    self.harness_config.max_rejections,
                    inst.template_id,
                    dict(args),
                    observations,
                    len(rejected_submits),
                    remaining_s=None if deadline is None else deadline - time.monotonic(),
                    min_retry_headroom_s=self.harness_config.min_retry_headroom_s,
                )
                if feedback is not None:
                    rejected_submits.append(dict(args))  # sync, pre-await
                    observations.extend(events)
                    observations.append(
                        {"tool": "submit_answer", "arguments": dict(args), "result": feedback}
                    )
                    return {"content": [{"type": "text", "text": feedback}]}
                observations.extend(events)
            submit_box.append(dict(args))
            ack = await lab_execute_tool("submit_answer", args, None, None)
            observations.append({"tool": "submit_answer", "arguments": dict(args), "result": ack})
            return {"content": [{"type": "text", "text": ack}]}

        mcp_tools, allowed_tools, disallowed_tools = self._sdk_tool_config(
            inst, observations, _sdk_submit
        )
        server = create_sdk_mcp_server(name="lab", tools=mcp_tools)
        # subscription creds ONLY: pop ANTHROPIC_API_KEY so query() can't silently bill the Messages
        # API (and hit the rate wall Option W exists to dodge); restored in finally. SAFE because
        # the solver runs instances SEQUENTIALLY on one asyncio.Runner -- if the matrix is ever made
        # to run rollouts concurrently IN-PROCESS, this env mutation races (A's finally restores
        # the key mid-B) and must move to a per-query env= override instead.
        saved_key = os.environ.pop("ANTHROPIC_API_KEY", None)
        # Iteration-4 slot: method scaffolds append STATIC, template-keyed method-recipe text to
        # the system prompt (empty for BASELINE -> byte-identical prompt). Fail-open: a raising
        # or over-length scaffold is skipped with a __mechanism_error__ event.
        scaffold_text, scaffold_events = render_scaffolds(self._scaffolds, inst.template_id)
        observations.extend(scaffold_events)
        options = ClaudeAgentOptions(
            model=self.model,
            mcp_servers={"lab": server},
            allowed_tools=allowed_tools,
            disallowed_tools=disallowed_tools,
            permission_mode="bypassPermissions",
            setting_sources=[],  # no ambient CLAUDE.md / .claude config / project MCP servers
            # per-rollout overrides (None → window defaults); the ablation sets these tight.
            max_turns=self.max_turns if self.max_turns is not None else 14,
            max_budget_usd=self.max_budget_usd if self.max_budget_usd is not None else 6.0,
            system_prompt=(
                self.system_prompt + "\n\n" + scaffold_text if scaffold_text else self.system_prompt
            ),
        )
        started = time.monotonic()
        text_parts: list[str] = []
        cost = None
        usage = (
            None  # ResultMessage.usage -> token fallback when total_cost_usd is null (subscription)
        )
        result_model_usage = None
        assistant_usage_by_id: dict[str, dict] = {}
        result_subtype = None  # P7: SDK stop reason — tells truncation apart from a wrong answer
        served_models: set[str] = set()  # the model the SDK ACTUALLY served (drift guard)

        # Round 4 FULL-FIDELITY MESSAGE STREAM (the teacher recorder): the banked `trajectory`
        # holds tool EVENTS only — no assistant text between calls — which cannot be re-rendered
        # into an SFT conversation. Capture the ordered stream additively: assistant turns
        # (text + ALL tool calls incl. mcp__lab__, bare-named) and tool results (attached by
        # tool_use_id). Lives ONLY in extras["message_stream"] — build_record ignores unknown
        # extras keys, so traces/consumers are byte-unchanged; the teacher-generation script is
        # the one reader (writes the corpus sidecar).
        message_stream: list[dict] = []
        stream_result_by_id: dict[str, dict] = {}
        provider_tool_result_payloads: list[dict[str, Any]] = []

        def _sdk_receipt_extras() -> dict:
            return {
                "provider_credential_mode": "claude_subscription_api_key_removed",
                "anthropic_api_key_present_during_query": False,
                "assistant_usage_receipts": list(assistant_usage_by_id.values()),
                "result_model_usage": result_model_usage,
                "provider_tool_result_payloads": copy.deepcopy(provider_tool_result_payloads),
            }

        async def _drive():
            nonlocal cost, usage, result_subtype, result_model_usage
            self._enforce_run_admission()
            if self._gate2_dispatch_fn is not None:
                self._gate2_dispatch_fn()
            async for msg in query(prompt=inst.prompt, options=options):  # PROMPT ONLY
                if isinstance(msg, AssistantMessage):
                    served = getattr(msg, "model", None)
                    assistant_usage = getattr(msg, "usage", None)
                    message_id = getattr(msg, "message_id", None)
                    if isinstance(assistant_usage, dict) and assistant_usage:
                        if not message_id:
                            raise RuntimeError(
                                "Claude SDK supplied per-turn usage without a message_id"
                            )
                        receipt = {
                            "message_id": message_id,
                            "model": served,
                            "usage": dict(assistant_usage),
                        }
                        prior = assistant_usage_by_id.get(message_id)
                        if prior is not None and prior != receipt:
                            raise RuntimeError(
                                "Claude SDK supplied conflicting usage receipts for "
                                f"message_id={message_id!r}"
                            )
                        assistant_usage_by_id[message_id] = receipt
                    # skip SDK sentinels like `<synthetic>` (locally-generated continuation
                    # messages, not model routing) -- only real `claude-*` ids gate drift.
                    if served and not served.startswith("<"):
                        served_models.add(served)
                    turn: list[dict] = []
                    for b in msg.content:
                        if isinstance(b, TextBlock):
                            text_parts.append(b.text)
                            turn.append({"type": "text", "text": b.text})
                        elif isinstance(b, ToolUseBlock):
                            bare = b.name.removeprefix("mcp__lab__")
                            call = {
                                "type": "tool_call",
                                "id": b.id,
                                "name": bare,
                                "arguments": dict(b.input),
                            }
                            turn.append(call)
                            # P7: BUILT-IN tool calls (WebSearch etc.) do NOT route through our
                            # @tool side-effects — record them in observations too (lab mcp__
                            # tools self-capture there; filter to avoid double-counting).
                            if not b.name.startswith("mcp__"):
                                obs = {"tool": b.name, "arguments": dict(b.input), "result": None}
                                observations.append(obs)
                                builtin_by_id[b.id] = obs
                    if turn:
                        message_stream.append({"role": "assistant", "content": turn})
                elif isinstance(msg, UserMessage):
                    # tool RESULTS arrive here (not on the AssistantMessage) — attach by id.
                    for b in msg.content if isinstance(msg.content, list) else []:
                        if isinstance(b, ToolResultBlock):
                            provider_tool_result_payloads.append(
                                {
                                    "tool_use_id": b.tool_use_id,
                                    "content": copy.deepcopy(b.content),
                                }
                            )
                            normalized_content = normalize_tool_result_content(b.content)
                            if b.tool_use_id in builtin_by_id:
                                builtin_by_id[b.tool_use_id]["result"] = normalized_content
                            res = {
                                "role": "tool",
                                "tool_use_id": b.tool_use_id,
                                "content": normalized_content,
                            }
                            message_stream.append(res)
                            stream_result_by_id[b.tool_use_id] = res
                elif isinstance(msg, ResultMessage):
                    cost = getattr(msg, "total_cost_usd", None)
                    usage = getattr(msg, "usage", None)
                    result_model_usage = getattr(msg, "model_usage", None)
                    result_subtype = getattr(msg, "subtype", None)

        try:
            # per-rollout wall-clock backstop (a hung WebSearch must fail this instance, not stall
            # the matrix).
            if self.timeout_s is not None:
                await asyncio.wait_for(_drive(), timeout=self.timeout_s)
            else:
                await _drive()
        except AdmissionDeniedError:
            raise
        except TimeoutError as exc:
            # the wall-clock fired: the agent RAN but did not finish in time -- a legitimate
            # non-completion (the agent's reliability), NOT an apparatus failure. Round 3: SALVAGE
            # the last submit (accepted, else rejected) instead of discarding it -- the
            # answer-preserving exhaustion bound; the pre-round-3 path threw away a submitted
            # answer whenever the episode outlived it. Drift still invalidates (a drifted-then-
            # timed-out rollout must not smuggle a scored answer).
            answer = _salvage_answer(
                submit_box, rejected_submits, grader=inst.grader, template_id=inst.template_id
            )
            subtype = "timeout"
            if any(o.get("error_kind") == "sandbox_infra" for o in observations):
                subtype = "sandbox_infra"
            if _drifted_models(served_models, self.model):
                subtype = "model_drift"
            return answer, {
                "trajectory": observations,
                "raw": _safe_err(exc),
                "latency_ms": (time.monotonic() - started) * 1000,
                "result_subtype": subtype,
                "message_stream": message_stream,
                "served_models": sorted(served_models),
                **_sdk_receipt_extras(),
            }
        except Exception as exc:  # noqa: BLE001 — a live failure FAILS the instance, never crashes
            # _classify_agent_error splits a fair-shot non-completion (turns/budget -> KEEP) from an
            # APPARATUS failure (credit/auth/transport -> infra-excluded). Round 3: the KEPT
            # non-completions (turns/budget) salvage the last submit too -- a rejection-driven
            # retry makes turn exhaustion MORE likely by construction, and timeout-only salvage
            # would destroy answers on exactly the path the mechanism inflates (panel MAJOR).
            # agent_infra rows stay NO_ANSWER (infra-excluded downstream anyway).
            subtype = _classify_agent_error(str(exc))
            answer = NO_ANSWER
            if subtype in ("error_max_turns", "error_max_budget"):
                answer = _salvage_answer(
                    submit_box, rejected_submits, grader=inst.grader, template_id=inst.template_id
                )
            if any(o.get("error_kind") == "sandbox_infra" for o in observations):
                subtype = "sandbox_infra"
            if _drifted_models(served_models, self.model):
                subtype = "model_drift"
            return answer, {
                "trajectory": observations,
                "raw": _safe_err(exc),
                "latency_ms": (time.monotonic() - started) * 1000,
                "result_subtype": subtype,
                "message_stream": message_stream,
                "served_models": sorted(served_models),
                **_sdk_receipt_extras(),
            }
        finally:
            if saved_key is not None:
                os.environ["ANTHROPIC_API_KEY"] = saved_key
        # answer mapping OUTSIDE the try (mapper bugs crash loudly); input is backend-agnostic.
        # Round 3: the clean episode-end path shares the answer-preserving projection (last
        # ACCEPTED submit wins; with none, the last REJECTED submit -- an agent that gives up
        # after a rejection still grades on what it submitted).
        latency_ms = (time.monotonic() - started) * 1000
        answer = _salvage_answer(
            submit_box, rejected_submits, grader=inst.grader, template_id=inst.template_id
        )
        # A run_python APPARATUS failure (Docker/image/OOM/mount/host-timeout) is NOT a trust
        # outcome -> override the subtype so the matrix + the lift analysis EXCLUDE this rollout
        # instead of scoring the agent's downstream refusal/guess as a real miss (panel blocker).
        if any(o.get("error_kind") == "sandbox_infra" for o in observations):
            result_subtype = "sandbox_infra"
        # MODEL-DRIFT GUARD: the SDK must serve the pinned model. A friendly alias and its dated
        # snapshot are the SAME model (the API non-deterministically echoes either
        # `claude-haiku-4-5` or `claude-haiku-4-5-20251001` across a rollout's AssistantMessages),
        # so accept the snapshot of the pin via _model_matches; only a genuine swap to a DIFFERENT
        # model (e.g. a fresh Sonnet) drifts. INVALIDATE loudly on real drift (load_run hard-errors
        # on model_drift) so a swap can't skew the pinned numbers; served model recorded in `raw`.
        served = {m for m in served_models if m}
        drifted = {m for m in served if not _model_matches(m, self.model)}
        if drifted:
            result_subtype = "model_drift"
            text_parts.insert(0, f"<MODEL_DRIFT requested={self.model} served={sorted(served)}>")
        in_tok, out_tok = _usage_tokens(usage)
        extras = {
            "trajectory": observations,
            "raw": "\n".join(text_parts),
            "latency_ms": latency_ms,
            "cost": cost,
            "input_tokens": in_tok,  # token fallback -> a token x public-price cost proxy in
            "output_tokens": out_tok,  # lift_analysis when total_cost_usd is null (subscription)
            "result_subtype": result_subtype,
            "message_stream": message_stream,  # round 4 teacher recorder (sidecar-only reader)
            "served_models": sorted(served_models),
            **_sdk_receipt_extras(),
        }
        return answer, extras

    def close(self) -> None:
        """Terminal — do not reuse the solver after close(). Dispose the shared async engine's pool
        on the Runner's loop BEFORE closing it, so asyncpg connections aren't orphaned on a dead
        loop ('Event loop is closed' GC noise)."""
        if self._runner is not None:
            try:
                if self._gate2_tool_dispatcher is None:
                    from src.database import engine

                    self._runner.run(engine.dispose())
            except Exception:  # noqa: BLE001 — best-effort cleanup; never mask the real result
                pass
            self._runner.close()
            self._runner = None


def _create_u8b_gate2_successor_teacher_solver(
    *,
    gate2_guard: object,
    max_budget_usd: float,
    dispatch_fn: Callable[[], None],
    tool_dispatcher: Callable[[str, dict[str, Any]], Awaitable[str]],
) -> AgentSolver:
    """Construct the frozen U8B teacher policy under the successor authority only."""

    from decimal import Decimal

    from lab.experiments.round5_corpus_run import _TEACHER_STEER, TEACHER_MODEL
    from lab.harness_frame import SCAFFOLD_PSGC_V1
    from lab.qualification.u8b_gate2_execution import TEACHER_EPISODE_CAP_USD
    from lab.qualification.u8b_gate2_successor_execution import Gate2ProviderGuard

    if not isinstance(gate2_guard, Gate2ProviderGuard):
        raise TypeError("Gate 2 successor teacher factory requires the successor provider guard")
    if Decimal(str(max_budget_usd)) != TEACHER_EPISODE_CAP_USD:
        raise ValueError("Gate 2 successor teacher budget differs from the frozen episode cap")
    gate2_guard.revalidate_before_provider(local_only=True)
    return AgentSolver(
        model=TEACHER_MODEL,
        backend="agent-sdk",
        surface="ours",
        max_turns=20,
        max_budget_usd=max_budget_usd,
        timeout_s=600.0,
        harness_config=SCAFFOLD_PSGC_V1,
        system_prompt=_AGENT_SYSTEM_PROMPT + _TEACHER_STEER,
        _gate2_guard=gate2_guard,
        _gate2_factory_token=_U8B_GATE2_AGENT_FACTORY_TOKEN,
        _gate2_dispatch_fn=dispatch_fn,
        _gate2_tool_dispatcher=tool_dispatcher,
    )


def _create_u8b_gate2_v2_teacher_solver(
    *,
    gate2_guard: object,
    family: str,
    max_budget_usd: float,
    dispatch_fn: Callable[[], None],
    tool_dispatcher: Callable[[str, dict[str, Any]], Awaitable[str]],
) -> AgentSolver:
    """Construct the V2 teacher only after its exact proposal/grant guard succeeds."""

    from decimal import Decimal

    from lab.experiments.round5_corpus_run import _TEACHER_STEER, TEACHER_MODEL
    from lab.harness_frame import SCAFFOLD_PSGC_V1
    from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
    from lab.qualification.u8b_gate2_v3_execution import (
        PrimaryExecutionProposalV3,
        build_exact_provider_policy,
    )
    from lab.qualification.u8b_gate2_v4_execution import PrimaryExecutionProposalV4

    if not isinstance(gate2_guard, Gate2V2ProviderGuard):
        raise TypeError("Gate 2 V2 teacher factory requires the V2 provider guard")
    budgets = {"covoting": Decimal("0.69"), "pairwise": Decimal("0.80")}
    if family not in budgets:
        raise ValueError("Gate 2 V2 teacher family is not frozen")
    if Decimal(str(max_budget_usd)) != budgets[family]:
        raise ValueError("Gate 2 V2 teacher budget differs from the frozen family budget")
    gate2_guard.revalidate_before_provider(local_only=True)
    if not isinstance(
        gate2_guard.proposal,
        (PrimaryExecutionProposalV3, PrimaryExecutionProposalV4),
    ):
        raise TypeError("Gate 2 V2 teacher factory requires Proposal V3/V4 authority")
    if gate2_guard.proposal.provider_policy != build_exact_provider_policy():
        raise ValueError("Gate 2 V2 Claude provider policy differs from Proposal V3")
    return AgentSolver(
        model=TEACHER_MODEL,
        backend="agent-sdk",
        surface="ours",
        max_turns=20,
        max_budget_usd=max_budget_usd,
        timeout_s=600.0,
        harness_config=SCAFFOLD_PSGC_V1,
        system_prompt=_AGENT_SYSTEM_PROMPT + _TEACHER_STEER,
        _gate2_guard=gate2_guard,
        _gate2_factory_token=_U8B_GATE2_AGENT_FACTORY_TOKEN,
        _gate2_dispatch_fn=dispatch_fn,
        _gate2_tool_dispatcher=tool_dispatcher,
    )


def _create_u8b_gate2_teacher_solver(
    *,
    gate2_guard,
    max_budget_usd: float,
    dispatch_fn,
    tool_dispatcher,
) -> AgentSolver:
    """Construct only the already-frozen U8B teacher policy under its committed guard."""

    from decimal import Decimal

    from lab.experiments.round5_corpus_run import _TEACHER_STEER, TEACHER_MODEL
    from lab.harness_frame import SCAFFOLD_PSGC_V1
    from lab.qualification.u8b_gate2_execution import (
        TEACHER_EPISODE_CAP_USD,
        Gate2ProviderGuard,
    )

    if not isinstance(gate2_guard, Gate2ProviderGuard):
        raise TypeError("Gate 2 teacher factory requires the authenticated provider guard")
    if Decimal(str(max_budget_usd)) != TEACHER_EPISODE_CAP_USD:
        raise ValueError("Gate 2 teacher budget differs from the frozen episode cap")
    gate2_guard.revalidate_before_provider(local_only=True)
    return AgentSolver(
        model=TEACHER_MODEL,
        backend="agent-sdk",
        surface="ours",
        max_turns=20,
        max_budget_usd=max_budget_usd,
        timeout_s=600.0,
        harness_config=SCAFFOLD_PSGC_V1,
        system_prompt=_AGENT_SYSTEM_PROMPT + _TEACHER_STEER,
        _gate2_guard=gate2_guard,
        _gate2_factory_token=_U8B_GATE2_AGENT_FACTORY_TOKEN,
        _gate2_dispatch_fn=dispatch_fn,
        _gate2_tool_dispatcher=tool_dispatcher,
    )
