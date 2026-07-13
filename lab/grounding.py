"""Grounding reconciliation for the lift harness (Round 2R onward).

This module has been contract-hashed since REV 4.7. REV 5.0 added set-shaped reconciliation;
REV 6.0 adds full-schema completeness for fields-shaped answers.

Pre-registered semantics:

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

from lab.graders import _match_field, _norm
from lab.qualification.models import CoverageAssessment, CoverageAssessmentStatus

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


def _parse_member_positions(payload: dict) -> list[dict]:
    """Compact 2-col shape (get_member_vote_positions, REV 5.0): legend {id_prefix, options,
    columns} + rows of [vote_event_id_suffix, option_idx] — positions only, no event context."""
    pid = payload["person_id"]
    congress, chamber = _window(payload)
    legend = payload["legend"]
    prefix, options = legend["id_prefix"], legend["options"]
    return [
        {
            "vote_event_id": prefix + suffix,
            "person_id": pid,
            "congress": congress,
            "chamber": chamber,
            "option": options[o_idx],
        }
        for suffix, o_idx in payload["rows"]
    ]


def _parse_vote_event(payload: dict) -> list[dict]:
    """Event shape (get_vote_event, REV 5.0 — the family9 evidence channel): official event
    context + per-member rows carrying the VOTE-TIME (as-of) ``party``, which joins the
    normalized record shape as an optional key. The event payload names no congress; the
    window-tolerant ``_scoped`` treats a None window field as consistent."""
    eid = payload["vote_event_id"]
    return [
        {
            "vote_event_id": eid,
            "person_id": r["person_id"],
            "congress": None,
            "chamber": payload.get("chamber"),
            "option": r.get("option"),
            "party": r.get("party"),
            "result": payload.get("result"),
            "yes_count": payload.get("yes_count"),
            "no_count": payload.get("no_count"),
            "motion_text": payload.get("motion_text"),
        }
        for r in payload["records"]
    ]


# EXPLICIT ALLOWLIST — ours-surface domain tools only. Web tools are never provisioned here, so a
# web trajectory parses to zero records -> grounded=None (the allowlist, not a result:None shape,
# is the invariant; the real-web-fixture test pins it against a non-None fetch_url body).
_OURS_TOOL_PARSERS = {
    "get_member_voting_record": _parse_member_record,
    "get_member_voting_record_detailed": _parse_member_record_detailed,
    # REV 5.0 (the single round-5 movement): the compact pair tool + the family9 event tool.
    "get_member_vote_positions": _parse_member_positions,
    "get_vote_event": _parse_vote_event,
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
            # Context-aware merge: a later THIN record must not evict an earlier DETAILED one
            # (the briefing recompute needs event context; keep the richer record, last-write-wins
            # only on a tie in richness).
            old = dedup.get((pid, ev))
            if old is not None and _richness(old) > _richness(rec):
                continue
            dedup[(pid, ev)] = rec
    return list(dedup.values())


def _richness(rec: dict) -> int:
    return sum(1 for v in rec.values() if v is not None)


# --- Family-A briefing predicates (Round 2R E1) -------------------------------------------------
# SINGLE SOURCE for the five briefing semantics: the GOLD builder (lift_instances imports these —
# non-frozen importing to-be-frozen, never the reverse) and the grounding recompute both call the
# same functions, so gold and reconciliation cannot drift. Definitions pinned from the Phase-0
# censuses (docs/plans/2026-07-02-round2r-phase0-findings.md) and restated verbatim in the prompt.

PASSED_RESULTS = frozenset({"Passed", "Agreed to"})
FAILED_RESULTS = frozenset({"Failed"})
_SUSPENSION_PREFIX = "on motion to suspend the rules"  # 2/3 threshold; 240/1210 in-window
_VETO_OVERRIDE = "passage, objections of the president to the contrary notwithstanding"  # 7 events


def is_suspension(motion_text: Any) -> bool:
    return isinstance(motion_text, str) and motion_text.strip().lower().startswith(
        _SUSPENSION_PREFIX
    )


def is_supermajority_question(motion_text: Any) -> bool:
    """The finalized exclusion (Phase-0): suspension-of-the-rules + veto-override. A None/absent
    motion_text is EXCLUDED from the majority universe (conservative; census: zero in-window)."""
    if not isinstance(motion_text, str):
        return True
    m = motion_text.strip().lower()
    return m.startswith(_SUSPENSION_PREFIX) or m == _VETO_OVERRIDE


def classify_result(result: Any) -> bool | None:
    """True = passed-class, False = failed-class, None = unclassifiable (vocab drift; the GOLD
    path pre-asserts the vocabulary and never sees None — the recompute path skips the row)."""
    if result in PASSED_RESULTS:
        return True
    if result in FAILED_RESULTS:
        return False
    return None


def briefing_fields(rows: list[dict]) -> dict[str, int]:
    """The five Family-A fields over one member's joined (option, result, yes_count, no_count,
    motion_text) rows. LENIENT row handling (recompute path): a row with an unclassifiable
    result or missing tallies is skipped for the fields that need them — the gold path pre-runs
    `assert_briefing_rows` so lenient == strict there.

    - votes_cast:      rows where the member voted yea or nay (any question type)
    - losing_side:     yea on failed-class OR nay on passed-class (any question type)
    - suspension_yea:  yea on a suspension-of-the-rules question
    - narrow_wins:     majority-universe only — winning side with |yes-no| <= 5
    - pivotal:         majority-universe only — the flip predicate under the House tie-fails
                       rule: (passed ∧ yea ∧ yes-no <= 2) ∨ (failed ∧ nay ∧ no-yes <= 1)
    """
    fields = {
        "votes_cast": 0,
        "losing_side": 0,
        "suspension_yea": 0,
        "narrow_wins": 0,
        "pivotal": 0,
    }
    for r in rows:
        option = r.get("option")
        cast = option in ("yea", "nay")
        if cast:
            fields["votes_cast"] += 1
        passed = classify_result(r.get("result"))
        if cast and passed is not None:
            if (option == "yea" and not passed) or (option == "nay" and passed):
                fields["losing_side"] += 1
        if option == "yea" and is_suspension(r.get("motion_text")):
            fields["suspension_yea"] += 1
        yes, no = r.get("yes_count"), r.get("no_count")
        if (
            cast
            and passed is not None
            and isinstance(yes, int)
            and isinstance(no, int)
            and not is_supermajority_question(r.get("motion_text"))
        ):
            winning = (passed and option == "yea") or (not passed and option == "nay")
            if winning and abs(yes - no) <= 5:
                fields["narrow_wins"] += 1
            if (passed and option == "yea" and yes - no <= 2) or (
                not passed and option == "nay" and no - yes <= 1
            ):
                fields["pivotal"] += 1
    return fields


def assert_briefing_rows(rows: list[dict]) -> None:
    """GOLD-path gate (STOP-and-surface, per the lab hard rules): every result must classify
    (the in-window vocabulary is exactly {Passed, Agreed to, Failed} — a fourth value is data
    drift, not a row to skip), and on the majority universe the result class must agree with the
    tallies (the Phase-0 scan caught the veto overrides exactly this way; post-exclusion the
    scan is clean, so a violation here means the exclusion list is incomplete — fix the list +
    the REV, never silently drop)."""
    for r in rows:
        passed = classify_result(r.get("result"))
        if passed is None:
            raise ValueError(f"unclassifiable result {r.get('result')!r} (vocab drift): {r}")
        yes, no = r.get("yes_count"), r.get("no_count")
        if not isinstance(yes, int) or not isinstance(no, int):
            raise ValueError(f"NULL tallies (census said zero in-window): {r}")
        if not is_supermajority_question(r.get("motion_text")) and passed != (yes > no):
            raise ValueError(
                f"result<->tally inconsistency on a majority question -- the supermajority "
                f"exclusion list is incomplete: {r}"
            )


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


def _recompute_briefing(params: dict, records: list[dict]) -> dict | None:
    """Family-A recompute: the SAME five predicates the gold builder uses, over the agent's
    retrieved CONTEXT-COMPLETE records (result + tallies + motion_text present — the detailed
    tool's shape). A thin-only retrieval cannot verify ANY briefing field: partial-context
    verification would let four hallucinated fields hide behind one verifiable votes_cast, so
    context-incomplete scopes return None (cannot reconcile), never a partial fraction."""
    scoped = _scoped(records, params, params.get("person_id"))
    ctx_rows = [
        r
        for r in scoped
        if classify_result(r.get("result")) is not None
        and isinstance(r.get("yes_count"), int)
        and isinstance(r.get("no_count"), int)
        and "motion_text" in r
    ]
    if not ctx_rows:
        return None
    return briefing_fields(ctx_rows)


def _recompute_covoting(params: dict, records: list[dict]) -> set | None:
    """REV 5.0: the covoting disagreement SET over both members' scoped records — events where
    both cast a yea/nay AND the options differ. BOTH scopes required (the pairwise precedent):
    an empty partner scope is "cannot reconcile", never "verified empty" — treating it as empty
    would credit a blind [] answer with grounded=1.0 (the lazy-empty exploit). Consequence,
    pinned in REV 5.0 §2: the crossbody-empty twin grounds to None BY DESIGN; probe/calibration
    verdicts read kind=answerable cells only."""
    ra = {
        r["vote_event_id"]: r.get("option")
        for r in _scoped(records, params, params.get("person_a"))
    }
    rb = {
        r["vote_event_id"]: r.get("option")
        for r in _scoped(records, params, params.get("person_b"))
    }
    if not ra or not rb:
        return None
    return {
        ev
        for ev, a_opt in ra.items()
        if a_opt in ("yea", "nay") and rb.get(ev) in ("yea", "nay") and a_opt != rb.get(ev)
    }


def _recompute_party(params: dict, records: list[dict]) -> set | None:
    """REV 5.0: the named (event, member)'s VOTE-TIME party from retrieved get_vote_event
    evidence — a singleton set (set_match's shape). No evidence, or self-contradictory
    evidence (>1 distinct party across retrieved rows), reconciles to None, never a guess."""
    eid, pid = params.get("vote_event_id"), params.get("person_id")
    parties = {
        r.get("party")
        for r in records
        if r.get("vote_event_id") == eid and r.get("person_id") == pid and r.get("party")
    }
    if len(parties) != 1:
        return None
    return parties


# Template-id dispatch is a SECOND frozen axis beside grader-name (once this file is hashed).
# Pure table + hard ``None`` default + the GROUNDING_EXEMPT coverage test keep it growing only
# deliberately.
_RECOMPUTERS = {
    "lift.member_summary_118house": _recompute_member_summary,
    "lift.pairwise_118house": _recompute_pairwise,
    "lift.member_briefing5_118house": _recompute_briefing,
    # REV 5.0 (the single round-5 movement): the widened families.
    "lift.pairwise2_118house": _recompute_pairwise,  # payload-agnostic; new tool, same fold
    "lift.covoting_118house": _recompute_covoting,
    "lift.party_at_vote": _recompute_party,
}

# REV 5.0: templates whose answers reconcile as SETS (Jaccard over _norm'd elements) rather
# than per-field dicts. Membership here is contract semantics — the dict path stays
# byte-identical for every template NOT listed.
_SET_SHAPED = frozenset({"lift.covoting_118house", "lift.party_at_vote"})

# Registered lift templates with NO recomputer must be listed here with a reason (the coverage
# test walks solvers' lift registrations and requires membership in exactly one of the two).
GROUNDING_EXEMPT: dict[str, str] = {}


def _claimed_set(answer: Any) -> set | None:
    """REV 5.0: normalize a set-shaped answer to its ``_norm``'d element set. A scalar string
    is a singleton claim; an EMPTY list is a legitimate claim (the crossbody-empty answer);
    anything else (dicts, None, non-scalar elements) is unreconcilable."""
    if isinstance(answer, str):
        return {_norm(answer)}
    if isinstance(answer, (list, tuple, set, frozenset)):
        out = set()
        for x in answer:
            if not isinstance(x, (str, int, float, bool)):
                return None
            out.add(_norm(x) if isinstance(x, str) else x)
        return out
    return None


def ground_answer(
    template_id: str,
    params: dict,
    answer: Any,
    records: list[dict],
    *,
    coverage: CoverageAssessment | None = None,
) -> float | None:
    """Fraction of the answer that re-derives from the scoped retrieved records.

    Hard default ``None``: an unknown template never raises and never scores 0.0. ``None`` when
    the recomputer cannot reconcile (empty scope / missing member); a float in [0,1] otherwise —
    0.0 means the answer is wholly contradicted by the agent's own retrieval.

    Two shapes (REV 5.0): templates in ``_SET_SHAPED`` reconcile as sets — grounded is the
    Jaccard overlap |claimed ∩ derived| / |claimed ∪ derived| over ``_norm``'d elements
    (both-empty = 1.0: an empty claim matching an empty derivation IS full reconciliation).
    Every other template takes the fields path. REV 6 makes that path schema-complete:
    missing and extra answer fields consume denominator mass, so a partial claim can never
    receive grounded=1.0 merely because every field it chose to submit was supported."""
    if template_id == "lift.pairwise2_118house" and (
        coverage is None or coverage.status != CoverageAssessmentStatus.COMPLETE
    ):
        return None
    recompute = _RECOMPUTERS.get(template_id)
    if recompute is None:
        return None
    if template_id in _SET_SHAPED:
        claimed = _claimed_set(answer)
        if claimed is None:
            return None
        derived = recompute(params or {}, records)
        if derived is None:
            return None
        derived = {_norm(x) if isinstance(x, str) else x for x in derived}
        union = claimed | derived
        if not union:
            return 1.0
        return float(len(claimed & derived) / len(union))
    if not isinstance(answer, dict) or not answer:
        return None  # fields-shaped templates only in round 2R; non-dict answers unreconcilable
    derived = recompute(params or {}, records)
    if derived is None:
        return None
    # REV 6 completeness channel: score over the UNION of expected (derived) and submitted
    # keys. Missing expected fields and unsupported extras are explicit zeroes. Before this,
    # the common-key denominator let {"agreements": correct} ground at 1.0 while omitting
    # shared_events; that slack was then amplified by the SFT corpus filter.
    keys = set(derived) | set(answer)
    if not keys:
        return None
    return float(
        mean(
            float(k in derived and k in answer and _match_field(derived[k], answer[k]))
            for k in keys
        )
    )


def grounded_for_row(row: dict) -> float | None:
    """Grounding over one PERSISTED TraceRecord row (the dev-screen sidecar's entry point; the
    identical computation moves into ``solve_grade_write`` at the REV 4.7 freeze)."""
    from lab.qualification.outcomes import coverage_assessment_for_row, typed_row_claim_excluded

    if typed_row_claim_excluded(row) is True:
        return None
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
        coverage=coverage_assessment_for_row(row),
    )
