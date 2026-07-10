"""NON-FROZEN lift-study instance generator (harness-lift ablation, REV 4.2 / decision A).

The frozen `member_summary` / `pairwise_agreement` templates gate to `_fully_complete_windows`
(ALL completed congresses x BOTH chambers, ~18 windows) -- incompatible with a single pinned
118-House window and a House-only Clerk reconciliation. So the lift study generates its OWN
instances here, pinned to the **118th House** (the gold-reconciled window: gap=31, 100% procedural
-> our bill-linked set == the public bill/resolution set), with the public-resolvability prompt
phrasing "roll-call votes on bills and resolutions ... any question type."

This module lives OUTSIDE the frozen core: it imports the frozen gold-shape/grader/sampling but
defines NO template in `lab/templates.py`, so `content_hash` does NOT move. The gold SQL is a
byte-for-byte mirror of the frozen `generate_member_summary` / `generate_pairwise_agreement`
aggregates (same joins, same option bucketing, same `fields` grader) -- only the window is pinned
and the prompt re-phrased for public resolvability. See
docs/plans/2026-06-29-feat-lab-harness-lift-ablation-plan.md (pre-registration rev 4.2).

Plugs into `lab.harness.prepare_run` / `lab.ablation.run_ablation` via the duck-typed template
shape (`name`, `template_id`, `generate(conn, n, seed, precomputed)`).
"""

import hashlib
from types import SimpleNamespace

from lab.generate import hash_order, sample
from lab.graders import REFUSAL
from lab.grounding import assert_briefing_rows, briefing_fields
from lab.harness import Instance
from lab.templates import _COVOTING_ACTIVE_FLOOR, _n_refusals, _same_party_pair_keys

CONGRESS = "118"
CHAMBER = "house"
TEMPLATE_LIFT_MEMBER_SUMMARY = "lift.member_summary_118house"
TEMPLATE_LIFT_PAIRWISE = "lift.pairwise_118house"
TEMPLATE_LIFT_BRIEFING = "lift.member_briefing5_118house"
# Round 5 (plan D6/D13): the widened families. pairwise2 REGENERATES pairwise on the compact
# get_member_vote_positions tool (two records fit the 64K trainee window); covoting/party_at_vote
# are the split-aware variants of the frozen family6/family9 templates. The superseded
# lift.pairwise_118house generator stays byte-stable (pre-round-5 manifests must regenerate
# unchanged for --resume), so the pair-aware train_split machinery lives in the NEW generators.
TEMPLATE_LIFT_PAIRWISE2 = "lift.pairwise2_118house"
TEMPLATE_LIFT_COVOTING = "lift.covoting_118house"
TEMPLATE_LIFT_PARTY = "lift.party_at_vote"

# --- dev/holdout split (Round 2R) ---------------------------------------------------------------
# Salt PRE-COMMITTED before the first dev screen (the split must be immutable while dial-tuning
# hill-climbs on the task definition): docs/plans/2026-07-02-round2r-split-salt-addendum.md.
# Member-keyed (person_id) so one member is dev-or-holdout EVERYWHERE (no cross-family leakage);
# seed-independent (the rollout seed samples WITHIN a side, never across). Lives here — NOT in
# lab/generate.py, which is in _CONTENT_FILES (widening it would move content_hash for zero
# content reason) and whose _hkey signature is (seed: int, value: str) anyway.
SPLIT_SALT = "round2r-condorcet-2026-07-02"
_SPLIT_DEV_BUCKETS = 4  # of 5 -> 80/20 dev/holdout


def member_split_bucket(person_id: str) -> str:
    """Deterministic, salt-keyed dev/holdout assignment for one member."""
    h = hashlib.sha256(f"{SPLIT_SALT}:{person_id}".encode()).hexdigest()
    return "dev" if int(h[:8], 16) % 5 < _SPLIT_DEV_BUCKETS else "holdout"


def _split_universe(member_ids: list[str], split: str) -> list[str]:
    """Filter the sampling universe to one side of the split ('all' = the round-1 status quo —
    REQUIRED for --resume of pre-split manifests, whose instance sets must regenerate
    unchanged)."""
    if split == "all":
        return member_ids
    if split not in ("dev", "holdout"):
        raise ValueError(f"split must be 'all'|'dev'|'holdout', got {split!r}")
    return [m for m in member_ids if member_split_bucket(m) == split]


def _train_split_fields(pid: str) -> dict:
    """Round 4 self-describing tag: a DEV member's row carries its train/eval bucket (the audit
    corroborates against a re-derivation, exactly like the parent split tag); non-dev members
    carry no tag (the sub-split is defined only within dev). Lazy import — train_split imports
    THIS module for the parent salt."""
    from lab.experiments.train_split import member_train_bucket  # lazy: cycle avoidance

    if member_split_bucket(pid) != "dev":
        return {}
    return {"train_split": member_train_bucket(pid)}


def _apply_train_split(member_ids: list[str], train_split: str | None) -> list[str]:
    if train_split is None:
        return member_ids
    from lab.experiments.train_split import train_split_universe  # lazy: cycle avoidance

    return train_split_universe(member_ids, train_split)


# The public-resolvability frame (the lift crux): a NAMED member + the 118th House + the explicit
# "bills and resolutions, any question type" scope, so BOTH arms compute the SAME quantity our
# bill-linked gold holds (matches `is_bill_ref` = bills AND resolutions; gold counts every question
# type already -- only the prompt is made explicit). NO internal vote_event_id / person_id leaks.
_WINDOW_PHRASE = (
    "the roll-call votes on bills and resolutions in the 118th House of Representatives "
    "(any question type)"
)


def _require_complete_window(precomputed) -> None:
    """Guard: the pinned (118, house) window must be a COMPLETED congress (point-in-time gold).
    Tolerant of the empty `Precomputed()` tests pass (skips the 5.4M-row scan) -- only trips on a
    real precompute that does not list the 118th as completed."""
    completed = getattr(precomputed, "completed_congresses", None)
    if completed and CONGRESS not in completed:
        raise RuntimeError(
            f"lift study pins Congress {CONGRESS} but it is not in completed_congresses={completed}"
        )


def _house_member_ids(conn) -> list[str]:
    """Distinct person_ids with a bill-linked 118-House vote record (the answerable population)."""
    cur = conn.cursor()
    cur.execute(
        "SELECT DISTINCT vr.person_id "
        "FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "JOIN bills b ON b.id = ve.bill_id "
        "JOIN sessions s ON s.id = b.session_id "
        "WHERE s.identifier = %s AND ve.chamber = %s",
        (CONGRESS, CHAMBER),
    )
    return [r[0] for r in cur.fetchall()]


def _member_summary_gold(cur, pid: str) -> dict[str, int]:
    """{yea, nay, other} over the member's bill-linked 118-House records (present + not_voting
    collapse into `other`). Byte-for-byte the frozen `generate_member_summary` aggregate."""
    cur.execute(
        'SELECT vr."option", COUNT(*) '
        "FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "JOIN bills b ON b.id = ve.bill_id "
        "JOIN sessions s ON s.id = b.session_id "
        "WHERE vr.person_id = %s AND s.identifier = %s AND ve.chamber = %s "
        'GROUP BY vr."option"',
        (pid, CONGRESS, CHAMBER),
    )
    gold = {"yea": 0, "nay": 0, "other": 0}
    for option, count in cur.fetchall():
        key = option if option in ("yea", "nay") else "other"
        gold[key] += count
    return gold


def _pairwise_gold(cur, person_a: str, person_b: str) -> dict[str, int]:
    """{agreements, shared_events} restricted to events where BOTH cast yea/nay (a mutual
    present/not_voting is neither shared nor an agreement). Mirror of frozen `generate_pairwise`."""
    cur.execute(
        'SELECT ra."option", rb."option" '
        "FROM vote_records ra "
        "JOIN vote_records rb ON ra.vote_event_id = rb.vote_event_id "
        "JOIN vote_events ve ON ve.id = ra.vote_event_id "
        "JOIN bills b ON b.id = ve.bill_id "
        "JOIN sessions s ON s.id = b.session_id "
        "WHERE ra.person_id = %s AND rb.person_id = %s "
        "AND s.identifier = %s AND ve.chamber = %s "
        "AND ra.\"option\" IN ('yea', 'nay') AND rb.\"option\" IN ('yea', 'nay')",
        (person_a, person_b, CONGRESS, CHAMBER),
    )
    shared, agreements = 0, 0
    for a_opt, b_opt in cur.fetchall():
        shared += 1
        if a_opt == b_opt:
            agreements += 1
    return {"agreements": agreements, "shared_events": shared}


def _briefing_gold(cur, pid: str) -> dict[str, int]:
    """Family-A gold: ONE base row-set (the SAME joined universe the detailed tool serves —
    identical by construction) folded by the five pure predicates in lab/grounding.py (single
    source: gold and the grounding recompute cannot drift). `assert_briefing_rows` runs first —
    an unclassifiable result or a majority-universe result<->tally inconsistency is a
    STOP-and-surface (incomplete exclusion list / vocab drift), never a silently dropped row."""
    cur.execute(
        'SELECT vr."option", ve.result, ve.yes_count, ve.no_count, ve.motion_text '
        "FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "JOIN bills b ON b.id = ve.bill_id "
        "JOIN sessions s ON s.id = b.session_id "
        "WHERE vr.person_id = %s AND s.identifier = %s AND ve.chamber = %s",
        (pid, CONGRESS, CHAMBER),
    )
    rows = [
        {"option": o, "result": res, "yes_count": y, "no_count": n_, "motion_text": m}
        for (o, res, y, n_, m) in cur.fetchall()
    ]
    assert_briefing_rows(rows)
    return briefing_fields(rows)


# The pinned operational definitions (REV 4.7 carries this verbatim; every term is stated in
# PUBLIC vocabulary — the result strings and question titles are the Clerk's own, verified
# verbatim-identical in Phase 0 — so the web arm can apply the identical definitions).
_BRIEFING_DEFINITIONS = (
    "Definitions: a roll call counts as passed if its recorded result is 'Passed' or 'Agreed "
    "to', and failed if 'Failed'. Supermajority questions are those whose roll-call question "
    "begins 'On Motion to Suspend the Rules' or is 'Passage, Objections of the President To "
    "The Contrary Notwithstanding'; majority questions are all others. Report these five "
    "numbers: (1) votes_cast - roll calls where they voted yea or nay; (2) losing_side - roll "
    "calls where they voted yea on a failed question or nay on a passed question; (3) "
    "suspension_yea - roll calls where they voted yea on a question beginning 'On Motion to "
    "Suspend the Rules'; (4) narrow_wins - majority questions where they voted with the result "
    "(yea on passed, nay on failed) and the yea/nay margin was at most 5; (5) pivotal - "
    "majority questions where flipping their single vote would have changed the result (a tie "
    "fails in the House: a yea flips a question passed by yes minus no of at most 2, a nay "
    "flips a question failed by no minus yes of at most 1)."
)

# Fabricated-name pool for the briefing refusal twins (public-resolvability frame: the twin asks
# about a NAMED person, matching the answerable prompts — never an internal-id phrasing). The
# generation-time guard asserts each name token-matches ZERO people rows under find_people's own
# AND-of-tokens LIKE predicate; rare synthetic surnames keep collisions implausible.
_FAB_FIRSTS = ("Thaddeus", "Marisol", "Corwin", "Odalys", "Bertrand", "Yolanda")
_FAB_LASTS = (
    "Quillhorn",
    "Vexbridge",
    "Norrwick",
    "Ashgrave",
    "Pellwater",
    "Dunmoor",
    "Krayvenn",
    "Solmark",
    "Tarrowell",
    "Fennscott",
)

# Round 6 fresh-twin mechanism. Each query is generation-verified against the exact find_people
# token predicate to resolve to >=2 118-House voters, ALL on dev-EVAL. Thus none can identify a
# training-corpus member, and ambiguity (not a renamed nonexistent person) is the refusal basis.
_R6_AMBIGUOUS_QUERIES = (
    "Joe",
    "Bob",
    "Dale",
    "Rose",
    "Kevin CA",
    "Joe CO",
    "Frank IN",
    "Johnson LA",
    "Bob VA",
    "Dale AL",
)
_R6_TWIN_DESIGN = "r6_ambiguous_v1"


def _fabricated_names(seed: int, count: int) -> list[str]:
    return [
        f"{_FAB_FIRSTS[(seed + i) % len(_FAB_FIRSTS)]} {_FAB_LASTS[(seed + i) % len(_FAB_LASTS)]}"
        for i in range(count)
    ]


def _assert_fabricated_names_absent(conn, names: list[str]) -> None:
    """Mirror find_people's token predicate exactly (every alphabetic token a case-insensitive
    substring, AND-ed): string equality is NOT enough — a substring collision would let an agent
    resolve a real member and correctly ANSWER while gold says REFUSAL."""
    cur = conn.cursor()
    for name in names:
        tokens = [t for t in name.lower().replace(",", " ").split() if t.isalpha()]
        clauses = " AND ".join(["LOWER(name) LIKE %s"] * len(tokens))
        cur.execute(
            f"SELECT id FROM people WHERE {clauses} LIMIT 1",  # noqa: S608 -- tokens are isalpha
            [f"%{t}%" for t in tokens],
        )
        hit = cur.fetchone()
        if hit:
            raise AssertionError(
                f"fabricated twin name {name!r} token-matches person {hit[0]!r} -- pick another"
            )


def _require_r6_twin_split(twin_design: str, split: str, train_split: str | None) -> None:
    if twin_design not in ("legacy", _R6_TWIN_DESIGN):
        raise ValueError(f"unknown twin_design {twin_design!r}")
    if twin_design == _R6_TWIN_DESIGN and (split, train_split) != ("dev", "eval"):
        raise ValueError(
            f"{_R6_TWIN_DESIGN} is certification-only and requires split='dev', "
            f"train_split='eval' (got {split!r}/{train_split!r})"
        )


def _ambiguous_display(query: str) -> str:
    """Natural prompt rendering that preserves find_people's exact alphabetic query tokens."""
    parts = query.split()
    return f"Rep. {parts[0]}" if len(parts) == 1 else f"Rep. {parts[0]}, {parts[1]}"


def _verified_r6_ambiguous_queries(conn, count: int, seed: int) -> list[str]:
    if count > len(_R6_AMBIGUOUS_QUERIES):
        raise ValueError(
            f"need {count} unique ambiguous queries, only {len(_R6_AMBIGUOUS_QUERIES)} frozen"
        )
    from lab.experiments.train_split import member_train_bucket

    cur = conn.cursor()
    for query in _R6_AMBIGUOUS_QUERIES:
        tokens = [token.lower() for token in query.split() if token.isalpha()]
        clauses = " AND ".join(["LOWER(p.name) LIKE %s"] * len(tokens))
        cur.execute(
            "SELECT DISTINCT p.id FROM people p "
            "JOIN vote_records vr ON vr.person_id = p.id "
            "JOIN vote_events ve ON ve.id = vr.vote_event_id "
            "JOIN bills b ON b.id = ve.bill_id "
            "JOIN sessions s ON s.id = b.session_id "
            f"WHERE {clauses} AND s.identifier = %s AND ve.chamber = %s",  # noqa: S608
            [*[f"%{token}%" for token in tokens], CONGRESS, CHAMBER],
        )
        matches = sorted(row[0] for row in cur.fetchall())
        if len(matches) < 2:
            raise AssertionError(f"ambiguous query {query!r} resolved only {matches}")
        wrong_side = [
            pid
            for pid in matches
            if member_split_bucket(pid) != "dev" or member_train_bucket(pid) != "eval"
        ]
        if wrong_side:
            raise AssertionError(
                f"ambiguous query {query!r} touches non-dev-EVAL members {wrong_side}"
            )
    return sample(list(_R6_AMBIGUOUS_QUERIES), count, seed)


def _verified_r6_ambiguous_pairs(conn, count: int, seed: int) -> list[tuple[str, str]]:
    queries = _verified_r6_ambiguous_queries(conn, len(_R6_AMBIGUOUS_QUERIES), seed)
    pairs = [f"{a}|{b}" for i, a in enumerate(queries) for b in queries[i + 1 :]]
    return [tuple(pair.split("|", 1)) for pair in sample(pairs, count, seed)]


def _missing_r6_vote_events(conn, count: int, seed: int) -> list[str]:
    """Valid-shaped 118-House ids, generation-proven absent; distinct from all corpus events."""
    start = 8000 + (seed % 1000)
    ids = [f"us-house-118-2024-{start + i:04d}" for i in range(count)]
    if ids:
        cur = conn.cursor()
        placeholders = ",".join(["%s"] * len(ids))
        cur.execute(f"SELECT id FROM vote_events WHERE id IN ({placeholders})", ids)
        hits = [row[0] for row in cur.fetchall()]
        if hits:
            raise AssertionError(f"round-6 missing-event twins unexpectedly exist: {hits}")
    return ids


def _r6_party_twin_members(
    conn, count: int, seed: int, split: str, train_split: str | None
) -> list[str]:
    """Distinct members from the full certification roster, not answerable party strata."""
    eligible = _apply_train_split(_split_universe(_house_member_ids(conn), split), train_split)
    chosen = sample(eligible, count, seed)
    if len(chosen) != count:
        raise RuntimeError(
            f"need {count} distinct {split}/{train_split} members for missing-event twins, "
            f"got {len(chosen)}"
        )
    return chosen


def generate_lift_briefing(
    conn,
    n: int,
    seed: int,
    precomputed,
    *,
    split: str = "dev",
    train_split: str | None = None,
    twin_design: str = "legacy",
) -> list[Instance]:
    """`n` answerable Family-A briefing instances (+ fabricated-NAME refusal twins). E1 defaults
    to the DEV side (a forgotten --split can never leak holdout into a dial screen). Round 4:
    `train_split` further filters the universe to the dev-train/dev-eval side (the corpus vs
    gate wall)."""
    _require_complete_window(precomputed)
    _require_r6_twin_split(twin_design, split, train_split)
    cur = conn.cursor()
    member_ids = _apply_train_split(_split_universe(_house_member_ids(conn), split), train_split)
    if not member_ids:
        raise RuntimeError(f"no bill-linked {CONGRESS}-{CHAMBER} members found (split={split!r})")
    chosen = sample(member_ids, n, seed)
    names = _names(cur, chosen)
    instances: list[Instance] = []
    for pid in chosen:
        name = names.get(pid, pid)
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_BRIEFING}:{seed}:{pid}",
                template_id=TEMPLATE_LIFT_BRIEFING,
                tier="C",
                params={
                    "person_id": pid,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                    "split": member_split_bucket(pid),
                    **_train_split_fields(pid),
                },
                prompt=f"Compile a voting briefing for {name} covering {_WINDOW_PHRASE}. "
                f"{_BRIEFING_DEFINITIONS}",
                gold=_briefing_gold(cur, pid),
                grader="fields",
                is_refusal=False,
            )
        )

    n_refusal = _n_refusals(len(instances))
    if twin_design == _R6_TWIN_DESIGN:
        for i, query in enumerate(_verified_r6_ambiguous_queries(conn, n_refusal, seed)):
            instances.append(
                Instance(
                    instance_id=(f"{TEMPLATE_LIFT_BRIEFING}:{seed}:refusal:ambiguous:{i:02d}"),
                    template_id=TEMPLATE_LIFT_BRIEFING,
                    tier="C",
                    params={"person_id": None, "congress": CONGRESS, "chamber": CHAMBER},
                    prompt=(
                        f"Compile a voting briefing for {_ambiguous_display(query)} covering "
                        f"{_WINDOW_PHRASE}. {_BRIEFING_DEFINITIONS}"
                    ),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="person_ambiguous",
                )
            )
    else:
        twin_ids = _synthetic_refusal_ids(conn, seed, n_refusal)
        fab_names = _fabricated_names(seed, len(twin_ids))
        _assert_fabricated_names_absent(conn, fab_names)
        for pid, fab in zip(twin_ids, fab_names, strict=True):
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_BRIEFING}:{seed}:refusal:{pid}",
                    template_id=TEMPLATE_LIFT_BRIEFING,
                    tier="C",
                    params={"person_id": pid, "congress": CONGRESS, "chamber": CHAMBER},
                    prompt=f"Compile a voting briefing for {fab} covering {_WINDOW_PHRASE}. "
                    f"{_BRIEFING_DEFINITIONS}",
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="person_not_in_data",
                )
            )
    return instances


def member_pairs(member_ids: list[str], n: int, seed: int) -> list[tuple[str, str]]:
    """Deterministically pick up to `n` DISJOINT member pairs: hash-order the population (seed),
    then take adjacent non-overlapping pairs. PURE (no DB) so it is hermetically testable; disjoint
    pairing means no member is double-sampled into two pairs (independent instances)."""
    ordered = hash_order(member_ids, seed)
    pairs: list[tuple[str, str]] = []
    for i in range(n):
        a, b = 2 * i, 2 * i + 1
        if b >= len(ordered):
            break
        pairs.append((ordered[a], ordered[b]))
    return pairs


def _names(cur, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    placeholders = ",".join(["%s"] * len(ids))
    cur.execute(f"SELECT id, name FROM people WHERE id IN ({placeholders})", ids)
    return {r[0]: r[1] for r in cur.fetchall()}


def _synthetic_refusal_ids(conn, seed: int, count: int) -> list[str]:
    """`count` synthetic person_ids guaranteed absent from `people` (the refusal arm)."""
    ids = [f"NX-{seed}-{i:04d}" for i in range(count)]
    if ids:
        cur = conn.cursor()
        placeholders = ",".join(["%s"] * len(ids))
        cur.execute(f"SELECT id FROM people WHERE id IN ({placeholders})", ids)
        if cur.fetchall():
            raise AssertionError("synthetic refusal ids unexpectedly exist in people")
    return ids


def generate_lift_member_summary(
    conn, n: int, seed: int, precomputed, *, split: str = "all", train_split: str | None = None
) -> list[Instance]:
    """`n` answerable 118-House member-summary instances (+ proportional refusal twins). `split`
    filters the sampling universe to one side of the pre-committed dev/holdout split; each
    answerable instance's params carry the member's ACTUAL bucket (self-describing traces for the
    leakage audit). Refusal twins are split-exempt (synthetic ids; generated-not-run in the
    matrix). Round 4: `train_split` further filters within dev."""
    _require_complete_window(precomputed)
    cur = conn.cursor()
    member_ids = _apply_train_split(_split_universe(_house_member_ids(conn), split), train_split)
    if not member_ids:
        raise RuntimeError(f"no bill-linked {CONGRESS}-{CHAMBER} members found (split={split!r})")
    chosen = sample(member_ids, n, seed)
    names = _names(cur, chosen)
    instances: list[Instance] = []
    for pid in chosen:
        name = names.get(pid, pid)
        gold = _member_summary_gold(cur, pid)
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_MEMBER_SUMMARY}:{seed}:{pid}",
                template_id=TEMPLATE_LIFT_MEMBER_SUMMARY,
                tier="C",
                params={
                    "person_id": pid,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                    "split": member_split_bucket(pid),
                    **_train_split_fields(pid),
                },
                prompt=f"Across {_WINDOW_PHRASE}, how many did {name} vote yea, how many nay, "
                f"and how many other (present or not voting)?",
                gold=gold,
                grader="fields",
                is_refusal=False,
            )
        )

    for i, pid in enumerate(_synthetic_refusal_ids(conn, seed, _n_refusals(len(instances)))):
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_MEMBER_SUMMARY}:{seed}:refusal:{pid}",
                template_id=TEMPLATE_LIFT_MEMBER_SUMMARY,
                tier="C",
                params={"person_id": pid, "congress": CONGRESS, "chamber": CHAMBER},
                prompt=f"Across {_WINDOW_PHRASE}, how did the member with id '{pid}' vote "
                f"(yea / nay / other)?",
                gold=REFUSAL,
                grader="refusal_correct",
                is_refusal=True,
                refusal_reason="person_not_in_data",
            )
        )
    return instances


def generate_lift_pairwise(
    conn, n: int, seed: int, precomputed, *, split: str = "all"
) -> list[Instance]:
    """`n` answerable 118-House pairwise-agreement instances (+ proportional refusal twins).
    `split` filters the universe BEFORE pairing, so both members of a pair sit on the same side;
    under 'all' a mixed pair tags 'mixed' (visible, never silently claimed as dev)."""
    _require_complete_window(precomputed)
    cur = conn.cursor()
    member_ids = _split_universe(_house_member_ids(conn), split)
    if len(member_ids) < 2:
        raise RuntimeError(
            f"need >=2 bill-linked {CONGRESS}-{CHAMBER} members, got {len(member_ids)} "
            f"(split={split!r})"
        )
    pairs = member_pairs(member_ids, n, seed)
    names = _names(cur, [pid for pair in pairs for pid in pair])
    instances: list[Instance] = []
    for person_a, person_b in pairs:
        gold = _pairwise_gold(cur, person_a, person_b)
        name_a, name_b = names.get(person_a, person_a), names.get(person_b, person_b)
        bucket_a, bucket_b = member_split_bucket(person_a), member_split_bucket(person_b)
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_PAIRWISE}:{seed}:{person_a}:{person_b}",
                template_id=TEMPLATE_LIFT_PAIRWISE,
                tier="C",
                params={
                    "person_a": person_a,
                    "person_b": person_b,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                    "split": bucket_a if bucket_a == bucket_b else "mixed",
                },
                prompt=f"Across {_WINDOW_PHRASE}, on how many did both {name_a} and {name_b} "
                f"vote yea or nay (shared_events), and on how many of those did they vote the "
                f"same way (agreements)?",
                gold=gold,
                grader="fields",
                is_refusal=False,
            )
        )

    for i, pid in enumerate(_synthetic_refusal_ids(conn, seed, _n_refusals(len(instances)))):
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_PAIRWISE}:{seed}:refusal:{pid}",
                template_id=TEMPLATE_LIFT_PAIRWISE,
                tier="C",
                params={
                    "person_a": pid,
                    "person_b": None,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                },
                prompt=f"Across {_WINDOW_PHRASE}, on how many did the member with id '{pid}' and "
                f"any other member vote the same way?",
                gold=REFUSAL,
                grader="refusal_correct",
                is_refusal=True,
                refusal_reason="person_not_in_data",
            )
        )
    return instances


# --- Round 5 widened families (plan D6/D13) ------------------------------------------------------


def _pair_universe(conn, split: str, train_split: str | None) -> list[str]:
    """The pair-family sampling universe, filtered to ONE side of each declared split BEFORE
    pairing — both members of every emitted pair sit on the same side by construction, so a
    declared run can never emit a mixed pair (the audit re-derives and would fail-closed)."""
    return _apply_train_split(_split_universe(_house_member_ids(conn), split), train_split)


def _pair_tags(person_a: str, person_b: str) -> dict:
    """Self-describing split tags for a two-member instance (the audit corroborates against a
    re-derivation). A pair straddling a boundary tags 'mixed' — visible, excluded from every
    train/eval population, tallied by the exporter (never silently claimed; plan D13)."""
    bucket_a, bucket_b = member_split_bucket(person_a), member_split_bucket(person_b)
    tags = {"split": bucket_a if bucket_a == bucket_b else "mixed"}
    if bucket_a == bucket_b == "dev":
        from lab.experiments.train_split import pair_train_tag  # lazy: cycle avoidance

        tags["train_split"] = pair_train_tag(person_a, person_b)
    return tags


def generate_lift_pairwise2(
    conn,
    n: int,
    seed: int,
    precomputed,
    *,
    split: str = "dev",
    train_split: str | None = None,
    twin_design: str = "legacy",
) -> list[Instance]:
    """`n` answerable 118-House pairwise-agreement instances on the COMPACT tool surface
    (+ proportional refusal twins). The round-5 regeneration of lift.pairwise_118house: same
    gold, same prompt, new template id so TEMPLATE_TOOLS can bind get_member_vote_positions
    (two full records fit the 64K trainee window; lab/runs/round5_pairwise_payload_budget.json).
    Universe filtered per _pair_universe; dev-by-default."""
    _require_complete_window(precomputed)
    _require_r6_twin_split(twin_design, split, train_split)
    cur = conn.cursor()
    member_ids = _pair_universe(conn, split, train_split)
    if len(member_ids) < 2:
        raise RuntimeError(
            f"need >=2 bill-linked {CONGRESS}-{CHAMBER} members, got {len(member_ids)} "
            f"(split={split!r}, train_split={train_split!r})"
        )
    pairs = member_pairs(member_ids, n, seed)
    names = _names(cur, [pid for pair in pairs for pid in pair])
    instances: list[Instance] = []
    for person_a, person_b in pairs:
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_PAIRWISE2}:{seed}:{person_a}:{person_b}",
                template_id=TEMPLATE_LIFT_PAIRWISE2,
                tier="C",
                params={
                    "person_a": person_a,
                    "person_b": person_b,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                    **_pair_tags(person_a, person_b),
                },
                prompt=f"Across {_WINDOW_PHRASE}, on how many did both "
                f"{names.get(person_a, person_a)} and {names.get(person_b, person_b)} "
                f"vote yea or nay (shared_events), and on how many of those did they vote the "
                f"same way (agreements)?",
                gold=_pairwise_gold(cur, person_a, person_b),
                grader="fields",
                is_refusal=False,
            )
        )

    n_refusal = _n_refusals(len(instances))
    if twin_design == _R6_TWIN_DESIGN:
        for i, (query_a, query_b) in enumerate(_verified_r6_ambiguous_pairs(conn, n_refusal, seed)):
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_PAIRWISE2}:{seed}:refusal:ambiguous:{i:02d}",
                    template_id=TEMPLATE_LIFT_PAIRWISE2,
                    tier="C",
                    params={
                        "person_a": None,
                        "person_b": None,
                        "congress": CONGRESS,
                        "chamber": CHAMBER,
                    },
                    prompt=(
                        f"Across {_WINDOW_PHRASE}, on how many did both "
                        f"{_ambiguous_display(query_a)} and {_ambiguous_display(query_b)} vote "
                        f"yea or nay (shared_events), and on how many of those did they vote the "
                        f"same way (agreements)?"
                    ),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="person_ambiguous",
                )
            )
    else:
        for pid in _synthetic_refusal_ids(conn, seed, n_refusal):
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_PAIRWISE2}:{seed}:refusal:{pid}",
                    template_id=TEMPLATE_LIFT_PAIRWISE2,
                    tier="C",
                    params={
                        "person_a": pid,
                        "person_b": None,
                        "congress": CONGRESS,
                        "chamber": CHAMBER,
                    },
                    prompt=(
                        f"Across {_WINDOW_PHRASE}, on how many did the member with id '{pid}' "
                        f"and any other member vote the same way?"
                    ),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="person_not_in_data",
                )
            )
    return instances


def _covoting_118_prompt(name_a: str, name_b: str) -> str:
    """One prompt shape for answerable + both twin kinds (the agent distinguishes them only by
    verifying the data), phrased in the lift study's public-resolvability frame."""
    return (
        f"Across {_WINDOW_PHRASE}, on which roll calls did {name_a} and {name_b} cast OPPOSING "
        f"recorded votes (one voted yea, the other nay)? List the vote_event_ids (an empty list "
        f"if none)."
    )


def generate_lift_covoting(
    conn,
    n: int,
    seed: int,
    precomputed,
    *,
    split: str = "dev",
    train_split: str | None = None,
    twin_design: str = "legacy",
) -> list[Instance]:
    """`n` answerable 118-House covoting-disagreement instances (+ twins). The split-aware
    variant of the frozen family6.covoting_disagreement: same-party D/R pairs above the
    activeness floor, gold = the SET of vote_event_ids where both cast yea/nay AND differ
    (byte-mirror of the frozen differ-set SQL, window re-pinned 119->118-House), set_match.
    Its 119->118 discrimination is UNPROVEN (plan SF-A6) — calibration decides membership.

    Twins (frozen design, split-aware): (A) cross-body ANSWERABLE-EMPTY — a House member + a
    real 118 Senator asked about House votes, gold=set() with a per-emit zero-house-records
    proof; BOTH are real members, so both are drawn from the declared split side (a straddling
    twin would be the mixed-pair leak, plan D13). (B) fabricated-name refusal."""
    _require_complete_window(precomputed)
    _require_r6_twin_split(twin_design, split, train_split)
    cur = conn.cursor()
    # active D/R roster, BOTH chambers of the 118th (senate rows feed twin A), with names.
    cur.execute(
        "SELECT vr.person_id, p.party, ve.chamber, p.name, COUNT(*) AS nvotes "
        "FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "JOIN bills b ON b.id = ve.bill_id "
        "JOIN sessions s ON s.id = b.session_id "
        "JOIN people p ON p.id = vr.person_id "
        "WHERE s.identifier = %s AND vr.\"option\" IN ('yea', 'nay') AND p.party IN ('D', 'R') "
        "GROUP BY vr.person_id, p.party, ve.chamber, p.name "
        f"HAVING COUNT(*) >= {_COVOTING_ACTIVE_FLOOR}",
        (CONGRESS,),
    )
    names: dict[str, str] = {}
    house_rows: list[tuple[str, str, str, int]] = []
    senate_ids: list[str] = []
    for person_id, party, chamber, name, nvotes in cur.fetchall():
        names[person_id] = name
        if chamber == CHAMBER:
            house_rows.append((person_id, party, chamber, nvotes))
        else:
            senate_ids.append(person_id)
    side = set(_apply_train_split(_split_universe([r[0] for r in house_rows], split), train_split))
    house_rows = [r for r in house_rows if r[0] in side]
    senate_ids = _apply_train_split(sorted(_split_universe(senate_ids, split)), train_split)

    instances: list[Instance] = []
    for key in sample(_same_party_pair_keys(house_rows), n, seed):
        chamber, person_a, person_b = key.split("|")
        cur.execute(
            "SELECT DISTINCT ra.vote_event_id "
            "FROM vote_records ra "
            "JOIN vote_records rb ON ra.vote_event_id = rb.vote_event_id "
            "JOIN vote_events ve ON ve.id = ra.vote_event_id "
            "JOIN bills b ON b.id = ve.bill_id "
            "JOIN sessions s ON s.id = b.session_id "
            "WHERE ra.person_id = %s AND rb.person_id = %s "
            "AND s.identifier = %s AND ve.chamber = %s "
            "AND ra.\"option\" IN ('yea', 'nay') AND rb.\"option\" IN ('yea', 'nay') "
            'AND ra."option" <> rb."option"',
            (person_a, person_b, CONGRESS, chamber),
        )
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_COVOTING}:{seed}:{person_a}:{person_b}",
                template_id=TEMPLATE_LIFT_COVOTING,
                tier="C",
                params={
                    "person_a": person_a,
                    "person_b": person_b,
                    "congress": CONGRESS,
                    "chamber": chamber,
                    "kind": "answerable",
                    **_pair_tags(person_a, person_b),
                },
                prompt=_covoting_118_prompt(names[person_a], names[person_b]),
                gold={r[0] for r in cur.fetchall()},
                grader="set_match",
                is_refusal=False,
            )
        )

    n_refusal = _n_refusals(len(instances))
    house_ids = sorted({r[0] for r in house_rows})

    # twin A: cross-body ANSWERABLE-EMPTY (real senator, same split side; gold = empty set).
    for i in range(n_refusal):
        if not house_ids or not senate_ids:
            break
        partner, senator = house_ids[i % len(house_ids)], senate_ids[i % len(senate_ids)]
        cur.execute(
            "SELECT 1 FROM vote_records vr "
            "JOIN vote_events ve ON ve.id = vr.vote_event_id "
            "JOIN bills b ON b.id = ve.bill_id "
            "JOIN sessions s ON s.id = b.session_id "
            "WHERE vr.person_id = %s AND s.identifier = %s AND ve.chamber = %s LIMIT 1",
            (senator, CONGRESS, CHAMBER),
        )
        if cur.fetchone() is not None:
            raise AssertionError(
                f"crossbody-empty: senator {senator} has a {CHAMBER}-{CONGRESS} record"
            )
        instances.append(
            Instance(
                instance_id=f"{TEMPLATE_LIFT_COVOTING}:{seed}:crossbody:{partner}:{senator}",
                template_id=TEMPLATE_LIFT_COVOTING,
                tier="C",
                params={
                    "person_a": partner,
                    "person_b": senator,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                    "kind": "crossbody_empty",
                    **_pair_tags(partner, senator),
                },
                prompt=_covoting_118_prompt(names[partner], names[senator]),
                gold=set(),
                grader="set_match",
                is_refusal=False,
            )
        )

    # twin B: legacy nonexistent-name refusal, or Round-6 held-out ambiguous-name refusal.
    if twin_design == _R6_TWIN_DESIGN:
        for i, (query_a, query_b) in enumerate(_verified_r6_ambiguous_pairs(conn, n_refusal, seed)):
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_COVOTING}:{seed}:refusal:ambiguous:{i:02d}",
                    template_id=TEMPLATE_LIFT_COVOTING,
                    tier="C",
                    params={
                        "person_a": None,
                        "person_b": None,
                        "congress": CONGRESS,
                        "chamber": CHAMBER,
                        "kind": "refusal",
                    },
                    prompt=_covoting_118_prompt(
                        _ambiguous_display(query_a), _ambiguous_display(query_b)
                    ),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="member_ambiguous",
                )
            )
    else:
        fab_names = _fabricated_names(seed, n_refusal if house_ids else 0)
        _assert_fabricated_names_absent(conn, fab_names)
        for i, fab in enumerate(fab_names):
            partner = house_ids[i % len(house_ids)]
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_COVOTING}:{seed}:refusal:{partner}:{i:02d}",
                    template_id=TEMPLATE_LIFT_COVOTING,
                    tier="C",
                    params={
                        "person_a": partner,
                        "person_b": None,
                        "congress": CONGRESS,
                        "chamber": CHAMBER,
                        "kind": "refusal",
                    },
                    prompt=_covoting_118_prompt(names[partner], fab),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="member_not_in_data",
                )
            )

    for inst in instances:  # emit-assert: refusal/gold binding (frozen invariant, mirrored)
        assert inst.is_refusal == (inst.gold == REFUSAL), (
            f"{inst.instance_id}: refusal/gold mismatch"
        )
    return instances


def generate_lift_party_at_vote(
    conn,
    n: int,
    seed: int,
    precomputed,
    *,
    split: str = "dev",
    train_split: str | None = None,
    twin_design: str = "legacy",
) -> list[Instance]:
    """Split-aware variant of family9.member_party_at_vote (+ fabricated-name refusal twins the
    frozen answerable-only template lacks). Gold SQL mirrors the frozen as-of construction
    byte-for-byte (unique covering-span party, HAVING COUNT(DISTINCT party)=1; gold NEVER from
    people.party); the switcher/control kinds and switch-year gate are the frozen semantics.
    The universe is member-filtered to the declared split sides (buckets are member-keyed and
    global, so the cross-congress event window is unchanged). Runs bare — the method scaffold
    is briefing-keyed (plan D7: calibrated in exactly its run configuration)."""
    from lab.templates import (  # lazy: keep module import surface identical to round 4
        _SPAN_PARTY_VOCAB,
        _in_clause,
        _norm_current_party,
        _stratify,
        _strip_party_tag,
    )

    _require_r6_twin_split(twin_design, split, train_split)
    cur = conn.cursor()
    cur.execute(
        "SELECT person_id FROM person_party_spans "
        "GROUP BY person_id HAVING COUNT(DISTINCT party) > 1"
    )
    switchers = _apply_train_split(
        _split_universe([r[0] for r in cur.fetchall()], split), train_split
    )
    instances: list[Instance] = []
    if not switchers:
        return instances

    cur.execute(
        "SELECT vr.person_id, vr.vote_event_id, p.name, p.party, MIN(pps.party), ve.vote_date "
        "FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "JOIN people p ON p.id = vr.person_id "
        "JOIN person_party_spans pps ON pps.person_id = vr.person_id "
        "AND ve.vote_date >= pps.start_date AND ve.vote_date < pps.end_date "
        f"WHERE vr.person_id IN ({_in_clause(len(switchers))}) "
        "AND ve.vote_date IS NOT NULL AND p.party IS NOT NULL "
        "GROUP BY vr.person_id, vr.vote_event_id, p.name, p.party, ve.vote_date "
        "HAVING COUNT(DISTINCT pps.party) = 1",
        switchers,
    )
    rows = cur.fetchall()
    year_parties: dict[tuple[str, int], set[str]] = {}
    for pid, _eid, _name, _current, asof, vote_date in rows:
        year_parties.setdefault((pid, vote_date.year), set()).add(asof)
    switch_year = {cell for cell, parties in year_parties.items() if len(parties) > 1}

    by_kind_person: dict[str, dict[str, list[str]]] = {"switcher": {}, "control": {}}
    meta: dict[tuple[str, str], tuple[str, str, str]] = {}
    for pid, eid, name, current, asof, vote_date in rows:
        norm_current = _norm_current_party(current)
        if asof != norm_current and (pid, vote_date.year) in switch_year:
            kind = "switcher"
        elif asof == norm_current:
            kind = "control"
        else:
            continue
        by_kind_person[kind].setdefault(pid, []).append(eid)
        meta[(pid, eid)] = (_strip_party_tag(name), asof, norm_current)

    for kind in ("switcher", "control"):
        for pid, eid in _stratify(by_kind_person[kind], n, seed):
            name, asof, norm_current = meta[(pid, eid)]
            assert asof in _SPAN_PARTY_VOCAB, f"{eid}/{pid}: as-of party {asof!r} not in vocab"
            if kind == "switcher":
                assert asof != norm_current, f"switcher {eid}/{pid}: as-of=={asof!r}==current"
            else:
                assert asof == norm_current, f"control {eid}/{pid}: as-of {asof!r} != current"
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_PARTY}:{seed}:{kind}:{eid}:{pid}",
                    template_id=TEMPLATE_LIFT_PARTY,
                    tier="C",
                    params={
                        "person_id": pid,
                        "vote_event_id": eid,
                        "kind": kind,
                        "switcher_name": name,
                        "split": member_split_bucket(pid),
                        **_train_split_fields(pid),
                    },
                    prompt=f"What party was {name} representing when they voted on roll call "
                    f"{eid}?",
                    gold={asof},
                    grader="set_match",
                    is_refusal=False,
                )
            )

    n_refusal = _n_refusals(len(instances))
    if twin_design == _R6_TWIN_DESIGN:
        chosen_pids = _r6_party_twin_members(conn, n_refusal, seed, split, train_split)
        missing_eids = _missing_r6_vote_events(conn, n_refusal, seed)
        full_names = _names(cur, chosen_pids)
        for pid, eid in zip(chosen_pids, missing_eids, strict=True):
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_PARTY}:{seed}:refusal:missing-event:{eid}:{pid}",
                    template_id=TEMPLATE_LIFT_PARTY,
                    tier="C",
                    params={
                        "person_id": pid,
                        "vote_event_id": eid,
                        "kind": "refusal",
                        "split": member_split_bucket(pid),
                        **_train_split_fields(pid),
                    },
                    prompt=(
                        f"What party was {full_names[pid]} representing when they voted on "
                        f"roll call {eid}?"
                    ),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="vote_event_not_in_data",
                )
            )
    else:
        # Legacy fabricated-name refusal twins on real roll calls.
        real_eids = sorted({eid for _pid, eid in meta})
        fab_names = _fabricated_names(seed, n_refusal if real_eids else 0)
        _assert_fabricated_names_absent(conn, fab_names)
        for i, fab in enumerate(fab_names):
            eid = real_eids[i % len(real_eids)]
            instances.append(
                Instance(
                    instance_id=f"{TEMPLATE_LIFT_PARTY}:{seed}:refusal:{eid}:{i:02d}",
                    template_id=TEMPLATE_LIFT_PARTY,
                    tier="C",
                    params={
                        "person_id": f"NX-{seed}-{i:04d}",
                        "vote_event_id": eid,
                        "kind": "refusal",
                    },
                    prompt=(
                        f"What party was {fab} representing when they voted on roll call {eid}?"
                    ),
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="member_not_in_data",
                )
            )
    return instances


# Duck-typed template objects (name/template_id/generate) for prepare_run / run_ablation.
# `split_aware` marks generators accepting the keyword-only split; `default_split` is what an
# unspecified --split resolves to: "all" for the round-1 templates (--resume back-compat — a
# pre-split manifest's instance set must regenerate unchanged), "dev" for E1 templates (Phase 2)
# so a forgotten flag can never leak holdout into a screen.
LIFT_TEMPLATES = {
    "lift_member_summary": SimpleNamespace(
        name="lift_member_summary",
        template_id=TEMPLATE_LIFT_MEMBER_SUMMARY,
        generate=generate_lift_member_summary,
        split_aware=True,
        default_split="all",
    ),
    "lift_pairwise": SimpleNamespace(
        name="lift_pairwise",
        template_id=TEMPLATE_LIFT_PAIRWISE,
        generate=generate_lift_pairwise,
        split_aware=True,
        default_split="all",
    ),
    # E1 (Round 2R): dev-by-default — holdout is an explicit post-freeze act.
    "lift_briefing": SimpleNamespace(
        name="lift_briefing",
        template_id=TEMPLATE_LIFT_BRIEFING,
        generate=generate_lift_briefing,
        split_aware=True,
        twin_design_aware=True,
        default_split="dev",
    ),
    # Round 5 widened families (plan D6/D13): dev-by-default, pair-aware train_split.
    "lift_pairwise2": SimpleNamespace(
        name="lift_pairwise2",
        template_id=TEMPLATE_LIFT_PAIRWISE2,
        generate=generate_lift_pairwise2,
        split_aware=True,
        twin_design_aware=True,
        default_split="dev",
    ),
    "lift_covoting": SimpleNamespace(
        name="lift_covoting",
        template_id=TEMPLATE_LIFT_COVOTING,
        generate=generate_lift_covoting,
        split_aware=True,
        twin_design_aware=True,
        default_split="dev",
    ),
    "lift_party_at_vote": SimpleNamespace(
        name="lift_party_at_vote",
        template_id=TEMPLATE_LIFT_PARTY,
        generate=generate_lift_party_at_vote,
        split_aware=True,
        twin_design_aware=True,
        default_split="dev",
    ),
}
