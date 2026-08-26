"""Mechanism registry — THE autonomous loop's ONLY editable code surface (Round 3).

MODULE CONTRACT (the frame enforces the rest — see lab/harness_frame.py):
  - This file holds REGISTRY ENTRIES ONLY: mechanism factories and the pure functions they
    return. No frame logic, no guards, no budgets, no I/O, no imports of gold/instance machinery.
  - A factory is `factory(**params) -> fn` where `fn(template_id, args, observations) -> str | None`
    (None = accept; a string = reject with that feedback). Feedback must satisfy the frame's
    runtime leak-guard: per-field match/mismatch language + a retry license, NO digits, no
    forbidden method tokens — a violation fails open as a mechanism error.
  - Mechanisms may read ONLY their arguments. `observations` is the agent's own tool trajectory;
    evidence parsing goes through lab.grounding.records_from_trajectory (read-only import of the
    contract-hashed module — NEVER modify grounding.py). No inst.gold, no inst.params, ever.
  - sha256 of this file's bytes = manifest.module_hashes["harness_mechanisms.py"] AND every trace
    row's policy["mechanisms_module_hash"] — each candidate edit is committed (with its journal
    INTENT entry) BEFORE any evaluation, so every hash resolves to bytes forever.

Mechanism #1 (Phase 2): `pre_submit_grounding_check` — reject-and-retry on self-inconsistency.
SCOPE-FROM-OWN-RETRIEVAL (the C1 resolution): the grade-time recompute needs `inst.params` for
scoping, which is walled from the solver; instead, candidate scopes are the distinct
(person_id, congress, chamber) triples parsed FROM THE AGENT'S OWN RETRIEVED RECORDS, and the
submit is accepted iff it reconciles against at least one complete scope. Consequences, stated:
wrong-member retrieval self-reconciles and PASSES this mechanism (entity-resolution errors are
out of its reach by design; grade-time grounding, which sees params, still catches them) — it
targets the dominant observed failure class, computation bugs. No bit of inst.params flows in.
"""

from collections.abc import Callable

from lab.graders import _match_field  # read-only import of the grader's own per-field equality
from lab.grounding import _RECOMPUTERS, records_from_trajectory  # read-only; NEVER modify


def _as_int(v):
    """Light pre-coercion mirroring the grade-time int fold (grade-time answers pass through
    solvers.coerce before ground_answer sees them; the mechanism sees RAW submit args)."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        s = v.strip()
        if s.lstrip("+-").isdigit():
            return int(s)
    return v


def _candidate_scopes(records: list[dict]) -> list[dict]:
    """The leak-free params substitutes: every distinct (person_id, congress, chamber) present in
    the agent's own records, WINDOW-COHERENT (panel MAJOR: person-only partitioning would pool a
    wrong-window exploration into the right member's scope, inflate every count, and false-reject
    a correct submission — _scoped's None-window tolerance handles parser-blind rows, so only
    concrete windows enumerate here; a person seen ONLY with blind windows scopes as (pid, None,
    None))."""
    per_person: dict[str, set] = {}
    for r in records:
        pid = r.get("person_id")
        if pid is None:
            continue
        win = (r.get("congress"), r.get("chamber"))
        per_person.setdefault(pid, set())
        if win != (None, None):
            per_person[pid].add(win)
    scopes = []
    for pid, wins in per_person.items():
        for congress, chamber in sorted(wins, key=str) or [(None, None)]:
            scopes.append({"person_id": pid, "congress": congress, "chamber": chamber})
    # Round 5 (declared, user-ratified 2026-07-08): PAIR scopes — the round-3 builder only ever
    # formed single-member scopes, so the pair recomputers (person_a/person_b) always saw empty
    # scopes and the verify-retry was silently INERT on two-member families (found live:
    # r5teach1 smoke — a wrong positional-zip pairwise submit sailed through unrejected).
    # Window-coherent like the singles; both orders enumerated (the current pair recomputers
    # are symmetric, but scope enumeration must not assume that).
    pids = sorted(per_person)
    for i, pa in enumerate(pids):
        for pb in pids[i + 1:]:
            shared_wins = (per_person[pa] & per_person[pb]) or {(None, None)}
            for congress, chamber in sorted(shared_wins, key=str):
                for a, b in ((pa, pb), (pb, pa)):
                    scopes.append(
                        {"person_a": a, "person_b": b, "congress": congress, "chamber": chamber}
                    )
    return scopes


def recompute_mismatch(template_id: str, answer: dict, records: list[dict]) -> list[str] | None:
    """The tri-state core SHARED by the runtime check and the tier-0 replay predicate (same
    function object — the estimates must attribute to what the interceptor runs):
      None -> cannot evaluate (no recomputer / no evaluable scope / no common fields)
      []   -> the answer reconciles against at least one complete candidate scope
      [f…] -> mismatched field names of the BEST (fewest-mismatch) scope
    Reuses the contract recomputers verbatim via synthetic params built from the records
    themselves — no reimplementation, no drift, no inst.params."""
    recompute = _RECOMPUTERS.get(template_id)
    if recompute is None or not isinstance(answer, dict) or not answer:
        return None
    # seam-audit L1: SET-shaped templates are DECLARED un-evaluable by this mechanism
    # (REV 5.0 §2 / REV 5.2 record) — previously an emergent no-op via key-in-set
    # accidents; now explicit, pinned, and immune to the latent derived[k]-on-a-set crash.
    from lab.grounding import _SET_SHAPED  # read-only, same import discipline as above

    if template_id in _SET_SHAPED:
        return None
    coerced = {k: _as_int(v) for k, v in answer.items()}
    best: list[str] | None = None
    for params in _candidate_scopes(records):
        derived = recompute(params, records)
        if derived is None:
            continue
        common = [k for k in coerced if k in derived]
        if not common:
            continue
        mismatched = sorted(k for k in common if not _match_field(derived[k], coerced[k]))
        if not mismatched:
            return []
        if best is None or len(mismatched) < len(best):
            best = mismatched
    return best


def replay_would_fire(row: dict) -> bool | None:
    """Tier-0 predicate over a persisted TraceRecord row (loop_harness.tier0_replay signature):
    would the mechanism have rejected this row's final answer? Same core as the runtime check."""
    answer = row.get("answer")
    if not isinstance(answer, dict):
        return None
    m = recompute_mismatch(
        row.get("template_id", ""), answer, records_from_trajectory(row.get("trajectory"))
    )
    return None if m is None else bool(m)


def pre_submit_grounding_check() -> Callable:
    """Mechanism #1 factory (no params in v1). Feedback carries per-field mismatch NAMES and a
    retry license ONLY — never values, counts, or digits (the frame's runtime guard enforces;
    field names are digit-free by construction)."""

    def check(template_id: str, args: dict, observations: list) -> str | None:
        if not isinstance(args, dict):
            return None
        answer = {k: v for k, v in args.items() if k != "refused"}
        m = recompute_mismatch(template_id, answer, records_from_trajectory(observations))
        if not m:  # None (cannot evaluate) or [] (reconciles) -> accept
            return None
        fields = ", ".join(m)
        return (
            "Pre-submit self-consistency check: comparing your submitted fields against the "
            f"vote records you already retrieved, these fields do NOT match your own records: "
            f"{fields}. Any other submitted fields match. Recompute the mismatched fields from "
            "your existing tool results — do not re-retrieve — and call submit_answer again "
            "with the corrected values."
        )

    return check


def pre_submit_grounding_check_freshpath() -> Callable:
    """Candidate #3 (r3-auto-1 iteration 3): copy-and-adapt of mechanism #1 with feedback that
    LICENSES A FRESH DERIVATION PATH. Iteration-2 forensics: 5/11 rejected agents re-ran their
    unchanged code and resubmitted IDENTICAL wrong numbers — the v1 retry license ('recompute
    from your existing tool results') steers them back into their own buggy code path. This
    variant names the trap and directs a from-scratch re-derivation of the flagged fields.
    Detection core unchanged (recompute_mismatch — same shared function)."""

    def check(template_id: str, args: dict, observations: list) -> str | None:
        if not isinstance(args, dict):
            return None
        answer = {k: v for k, v in args.items() if k != "refused"}
        m = recompute_mismatch(template_id, answer, records_from_trajectory(observations))
        if not m:
            return None
        fields = ", ".join(m)
        return (
            "Pre-submit self-consistency check: comparing your submitted fields against the "
            f"vote records you already retrieved, these fields do NOT match your own records: "
            f"{fields}. Any other submitted fields match. Your previous method produced these "
            "values, so re-running that code unchanged will reproduce the mismatch. Write FRESH "
            "code that re-reads the raw per-vote records you already have and re-derives ONLY "
            "the mismatched fields from scratch, then call submit_answer again with the "
            "corrected values."
        )

    return check


# name -> factory(**params) -> fn(template_id, args, observations) -> str | None
MECHANISM_REGISTRY: dict[str, Callable] = {
    "pre_submit_grounding_check": pre_submit_grounding_check,
    "pre_submit_grounding_check_freshpath": pre_submit_grounding_check_freshpath,
}


def briefing_method_recipe() -> Callable:
    """Candidate #4 (iteration 4): METHOD SCAFFOLD for the briefing template — a static
    implementation checklist appended to the system prompt BEFORE the agent computes. Targets
    the measured failure mode the verify-retry class could not fix (systematic method bugs;
    ~29% per-fire correction across v1/v2/v3): losing_side result-classification (the banked
    haiku bug matched results by ARRAY INDEX instead of by string, silently dropping every
    'Agreed to' event) and margin arithmetic. Content is strictly an operationalization of the
    PUBLIC prompt definitions + the tool's own legend documentation — no gold, no instance
    data, nothing underivable by the agent."""

    recipe = (
        "Implementation checklist for member voting briefings (follow exactly):\n"
        "1. Decode the columnar payload via its legend: for each row, map o -> legend.options, "
        "r -> legend.results, m -> legend.motions BY STRING VALUE. Never assume which index "
        "means which result — look up the string, then classify.\n"
        "2. Classify each event's result string: passed means the string is 'Passed' OR "
        "'Agreed to' (two distinct strings, BOTH count as passed); failed means 'Failed'. "
        "Common bug: comparing r to a hardcoded index drops every 'Agreed to' event and "
        "silently undercounts losing_side.\n"
        "3. Supermajority exclusion: a question is supermajority if its motion text begins "
        "'On Motion to Suspend the Rules' or equals 'Passage, Objections of the President To "
        "The Contrary Notwithstanding'. narrow_wins and pivotal are computed over the "
        "remaining (majority) questions ONLY; losing_side and votes_cast use ALL questions.\n"
        "4. Compute in one pass per definition: votes_cast = events voted yea or nay; "
        "losing_side = yea on failed + nay on passed; suspension_yea = yea where motion "
        "begins 'On Motion to Suspend the Rules'; narrow_wins = majority questions voted "
        "with the result and abs(yes - no) <= 5; pivotal = majority questions where (voted "
        "yea AND passed AND yes - no <= 2) OR (voted nay AND failed AND no - yes <= 1).\n"
        "5. Self-check before submitting: votes_cast must equal your yea-count plus nay-count; "
        "recount losing_side directly from the decoded strings, not from any intermediate "
        "index-based table."
    )

    def scaffold(template_id: str) -> str | None:
        return recipe if template_id == "lift.member_briefing5_118house" else None

    return scaffold


def pairwise2_method_recipe() -> Callable:
    """Static pairwise2 checklist derived only from the public prompt and tool schema."""

    recipe = (
        "Implementation checklist for pairwise voting agreement (follow exactly):\n"
        "1. Resolve each requested person independently and require one unambiguous match for "
        "each. If either name is absent or ambiguous, refuse; never choose a convenient match.\n"
        "2. Retrieve both complete voting-position records for the requested Congress and "
        "chamber. Index each record by its stable vote-event identifier. Never align two arrays "
        "by position: missing votes make positional zips silently compare different events.\n"
        "3. Intersect the two event-identifier sets. For each shared event, count it only when "
        "both positions are yea or nay. That count is shared_events; present and not_voting do "
        "not count.\n"
        "4. Among those same shared yea/nay events, agreements is the count whose normalized "
        "positions are equal. Therefore zero <= agreements <= shared_events.\n"
        "5. Before submitting, recompute both counts directly from the identifier-keyed join "
        "and check the inequality; do not reuse a positional intermediate table."
    )

    def scaffold(template_id: str) -> str | None:
        return recipe if template_id == "lift.pairwise2_118house" else None

    return scaffold


# name -> factory(**params) -> fn(template_id) -> str | None  (STATIC text; template-keyed;
# fixed at config-authoring time — structurally unable to leak instance data)
SCAFFOLD_REGISTRY: dict[str, Callable] = {
    "briefing_method_recipe": briefing_method_recipe,
    "pairwise2_method_recipe": pairwise2_method_recipe,
}
