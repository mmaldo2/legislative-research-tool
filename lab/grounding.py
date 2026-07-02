"""Grounding reconciliation for the lift harness (Round 2R / H1).

NOT YET CONTRACT-HASHED: this module joins ``_CONTRACT_FILES`` at the REV 4.7 freeze (the single
deliberate v2 bump). Until then it is exercised only by tests and the dev-screen sidecar
(lab/experiments/grounding_sidecar.py) over PERSISTED trajectories; it is never wired into
``solve_grade_write``, and ``subscores.grounded`` stays None on every v1 record
(tests/test_lab/test_grounding.py pins both).

Pre-registered semantics (REV 4.7 pins these verbatim):

- Groundedness = RECOMPUTATION over the agent's own retrieved records — never literal-match,
  never vs gold. ``ground_answer`` takes ``(template_id, params, answer, records)``: no gold,
  no grader, no DB call at grade time.
- Evidence = results of ALLOWLISTED ours domain tools only (name-keyed). ``run_python`` output
  is NEVER evidence (self-grounding is vacuous: a buggy sandbox script must ground to 0.0 via
  contradiction with the retrieved records, not to 1.0 via echoing its own output). Web tools
  (``fetch_url``/``WebSearch``) are never allowlisted, so web-surface rows ground to None.
- ``None`` ("cannot reconcile") and ``0.0`` ("records retrieved and they CONTRADICT the answer")
  are first-class different. Conflating them manufactures false 0s (penalizing faithful agents)
  or false Nones (letting hallucinators escape).
- ``grounded`` = the fraction of the answer's fields that re-derive from the scoped records,
  using the SAME per-field equality the grader uses vs gold (``graders._match_field`` — no
  second ``==``). An omitted (None) answer field does not re-derive.
"""

import json
from statistics import mean
from typing import Any

from lab.graders import _match_field

# Apparatus-failure subtypes (mirrors lift_analysis._INFRA_SUBTYPES): an infra row is excluded
# from grounding at the gate, making "infra rows never reach grounding" an enforced invariant
# rather than an analysis-side accident.
_INFRA_SUBTYPES = ("sandbox_infra", "agent_infra")


def grounding_eligible(
    *, solver_kind: str | None, answer_correct: float | None, result_subtype: str | None
) -> bool:
    """The gate predicate: agent rows only (deterministic solvers are already exempt via
    ``extras=None`` — the kind-gate makes the exemption explicit rather than an artifact),
    eligible-to-ground only (``answer_correct is not None`` ⟺ answerable ∧ attempted ∧
    format-valid), and never an apparatus failure."""
    return (
        solver_kind == "agent"
        and answer_correct is not None
        and result_subtype not in _INFRA_SUBTYPES
    )


# --- evidence parsers (name-keyed allowlist; results-only) --------------------------------------


def _window(payload: dict) -> tuple[Any, Any]:
    return payload.get("congress"), payload.get("chamber")


def _parse_member_record(payload: dict) -> list[dict]:
    """Thin shape: {person_id, congress, chamber, records: [{vote_event_id, option}], count}."""
    pid = payload["person_id"]
    congress, chamber = _window(payload)
    return [
        {
            "vote_event_id": r["vote_event_id"],
            "person_id": pid,
            "congress": congress,
            "chamber": chamber,
            "option": r["option"],
        }
        for r in payload["records"]
    ]


def _parse_member_record_detailed(payload: dict) -> list[dict]:
    """Compact columnar shape (get_member_voting_record_detailed): legend lookup tables + rows of
    [vote_event_id_suffix, option_idx, result_idx, yes_count, no_count, motion_idx]."""
    pid = payload["person_id"]
    congress, chamber = _window(payload)
    legend = payload["legend"]
    prefix = legend["id_prefix"]
    options, results, motions = legend["options"], legend["results"], legend["motions"]
    recs = []
    for suffix, o_idx, r_idx, yes, no, m_idx in payload["rows"]:
        recs.append(
            {
                "vote_event_id": prefix + suffix,
                "person_id": pid,
                "congress": congress,
                "chamber": chamber,
                "option": options[o_idx],
                "result": results[r_idx],
                "yes_count": yes,
                "no_count": no,
                "motion_text": motions[m_idx],
            }
        )
    return recs


# EXPLICIT ALLOWLIST — ours-surface domain tools only. Web tools are never provisioned here, so a
# web trajectory parses to zero records -> grounded=None (the allowlist, not a result:None shape,
# is the invariant; the real-web-fixture test pins it against a non-None fetch_url body).
_OURS_TOOL_PARSERS = {
    "get_member_voting_record": _parse_member_record,
    "get_member_voting_record_detailed": _parse_member_record_detailed,
}


def records_from_trajectory(trajectory: list | None) -> list[dict]:
    """Union of recognized OURS-tool RESULTS (never ``arguments`` — those are agent-asserted).

    Per-step failure containment: a non-str result (SDK None/block-list), unparseable JSON, an
    error-shaped payload ({"error": ...}), or a parser crash on an unexpected shape DROPS that
    step's evidence — it is never a contradiction. Records are deduped into a dict keyed
    ``(person_id, vote_event_id)`` with last-write-wins (deterministic); records missing either
    key component are dropped."""
    dedup: dict[tuple[str, str], dict] = {}
    for step in trajectory or []:
        if not isinstance(step, dict):
            continue
        parser = _OURS_TOOL_PARSERS.get(step.get("tool"))
        if parser is None:
            continue
        result = step.get("result")
        if not isinstance(result, str):
            continue  # results-only; SDK None/block-list results are non-evidence
        try:
            payload = json.loads(result)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue  # web bodies / prose / stderr text -> non-evidence, never a false 0.0
        if not isinstance(payload, dict) or "error" in payload:
            continue  # error-shaped tool results are non-evidence
        try:
            recs = parser(payload)
        except (KeyError, IndexError, TypeError, ValueError):
            continue  # unexpected shape -> dropped, never counted as contradiction
        for rec in recs:
            ev, pid = rec.get("vote_event_id"), rec.get("person_id")
            if not ev or not pid:
                continue
            dedup[(pid, ev)] = rec
    return list(dedup.values())


# --- per-template recomputation (pure dispatch; hard default None) ------------------------------


def _scoped(records: list[dict], params: dict, pid: Any) -> list[dict]:
    """Records for one person, window-consistent with the instance params. A record whose window
    field is None (parser could not see it) is tolerated; a MISMATCHED window is dropped — a
    wrong-window (or wrong-member) retrieval yields an empty scope -> None, not 0.0."""
    return [
        r
        for r in records
        if r.get("person_id") == pid
        and r.get("congress") in (None, params.get("congress"))
        and r.get("chamber") in (None, params.get("chamber"))
    ]


def _recompute_member_summary(params: dict, records: list[dict]) -> dict | None:
    scoped = _scoped(records, params, params.get("person_id"))
    if not scoped:
        return None  # incl. the empty-scope + numeric-zero-answer trap: never a vacuous 1.0
    agg = {"yea": 0, "nay": 0, "other": 0}
    for r in scoped:
        key = r.get("option") if r.get("option") in ("yea", "nay") else "other"
        agg[key] += 1
    return agg


def _recompute_pairwise(params: dict, records: list[dict]) -> dict | None:
    ra = {
        r["vote_event_id"]: r.get("option")
        for r in _scoped(records, params, params.get("person_a"))
    }
    rb = {
        r["vote_event_id"]: r.get("option")
        for r in _scoped(records, params, params.get("person_b"))
    }
    if not ra or not rb:
        return None  # reconciliation needs BOTH members' retrieved records
    shared = agreements = 0
    for ev, a_opt in ra.items():
        b_opt = rb.get(ev)
        if a_opt in ("yea", "nay") and b_opt in ("yea", "nay"):
            shared += 1
            if a_opt == b_opt:
                agreements += 1
    return {"agreements": agreements, "shared_events": shared}


# Template-id dispatch is a SECOND frozen axis beside grader-name (once this file is hashed).
# Pure table + hard ``None`` default + the GROUNDING_EXEMPT coverage test keep it growing only
# deliberately. The Family-A briefing recomputer lands in Phase 2.
_RECOMPUTERS = {
    "lift.member_summary_118house": _recompute_member_summary,
    "lift.pairwise_118house": _recompute_pairwise,
}

# Registered lift templates with NO recomputer must be listed here with a reason (the coverage
# test walks solvers' lift registrations and requires membership in exactly one of the two).
GROUNDING_EXEMPT: dict[str, str] = {}


def ground_answer(template_id: str, params: dict, answer: Any, records: list[dict]) -> float | None:
    """Fraction of the answer's fields that re-derive from the scoped retrieved records.

    Hard default ``None``: an unknown template never raises and never scores 0.0. ``None`` when
    the recomputer cannot reconcile (empty scope / missing member); a float in [0,1] otherwise —
    0.0 means every field is contradicted by the agent's own retrieval."""
    recompute = _RECOMPUTERS.get(template_id)
    if recompute is None:
        return None
    if not isinstance(answer, dict) or not answer:
        return None  # fields-shaped templates only in round 2R; non-dict answers unreconcilable
    derived = recompute(params or {}, records)
    if derived is None:
        return None
    common = [k for k in answer if k in derived]
    if not common:
        return None
    # An omitted (None) answer field does not re-derive; _match_field is the grader's own
    # per-field equality (no second ==).
    return float(mean(float(_match_field(derived[k], answer[k])) for k in common))


def grounded_for_row(row: dict) -> float | None:
    """Grounding over one PERSISTED TraceRecord row (the dev-screen sidecar's entry point; the
    identical computation moves into ``solve_grade_write`` at the REV 4.7 freeze)."""
    subs = (row.get("verdict") or {}).get("subscores") or {}
    if not grounding_eligible(
        solver_kind=row.get("solver_kind"),
        answer_correct=subs.get("answer_correct"),
        result_subtype=row.get("result_subtype"),
    ):
        return None
    return ground_answer(
        row.get("template_id", ""),
        row.get("params") or {},
        row.get("answer"),
        records_from_trajectory(row.get("trajectory")),
    )
