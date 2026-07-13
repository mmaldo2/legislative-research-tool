"""REV 5.3 §4 retrospective regrade — dual-implementation, protocol-pinned BEFORE execution.

The 2026-07-09 external review found three submit-seam evaluator defects (S1 string-boolean
coercion, S2 twin-fabrication blindness, S3 unvalidated acks) that persisted acknowledged
submissions as __no_answer__ — overwhelmingly in BASE arms. This module re-derives every
row's answer from the final recorded submit_answer arguments in its trajectory, through TWO
implementations that must agree exactly, row by row:

  (a) FORENSIC — this module's own minimal mapper. Its field tables, refused-flag
      vocabulary, party-alias fold, and int coercion are re-declared literals implementing
      the INTENDED submit schema (the preregistered answer contracts), deliberately NOT
      imported from lab.solvers.
  (b) PRODUCTION — the repaired lab.solvers._map_submit_args.

Any (a)≠(b) disagreement is a PROTOCOL STOP (recorded, nonzero exit) — never a tie-break.

Grading uses the UNCHANGED contract-hashed graders; grounding for changed rows uses the
UNCHANGED contract-hashed ground_answer over the row's own trajectory (running pinned code
is not a contract move). Original run files are read-only; output is a versioned artifact
(report JSON + changed-rows JSONL) carrying input-file hashes.

Run: python -m lab.experiments.forensic_regrade
"""

import glob
import hashlib
import json
import math
import os
import sys
from collections import defaultdict

from lab.graders import grade
from lab.grounding import ground_answer, grounding_eligible, records_from_trajectory
from lab.solvers import _map_submit_args

# --- forensic literals (independent by design: DO NOT import these from lab.solvers) ------------

_NO_ANSWER = "__no_answer__"
_REFUSAL = "not_in_the_data"
_INFRA_SUBTYPES = {"sandbox_infra", "agent_infra"}

# The intended submit schema per template (from the preregistered answer contracts):
#   ("set", field)         -> list answer under `field`
#   ("set_scalar", field)  -> scalar-or-list answer under `field`, party-alias folded
#   ("fields", keys)       -> dict answer over `keys` (all numeric for the in-scope templates)
_SHAPES = {
    "lift.party_at_vote": ("set_scalar", "party"),
    "family9.member_party_at_vote": ("set_scalar", "party"),
    "lift.covoting_118house": ("set", "vote_event_ids"),
    "family6.covoting_disagreement": ("set", "vote_event_ids"),
    "lift.pairwise2_118house": ("fields", ("agreements", "shared_events")),
    "lift.pairwise_118house": ("fields", ("agreements", "shared_events")),
    "lift.member_summary_118house": ("fields", ("yea", "nay", "other")),
    "lift.member_briefing5_118house": (
        "fields",
        ("votes_cast", "losing_side", "suspension_yea", "narrow_wins", "pivotal"),
    ),
}

_PARTY_ALIASES = {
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


_ABSENT = object()


def _forensic_refused(value):
    """Intended flag semantics: JSON booleans + {"true","false"} (ci, stripped); an ABSENT key =
    not refused; anything else — including explicit null — = malformed (None). (Null-vs-absent
    is outcome-equivalent in the decision table: malformed and not-refused both defer to the
    answer fields; the distinction matters only for pre-ack validation, which is not regraded.)"""
    if value is _ABSENT:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v == "true":
            return True
        if v == "false":
            return False
    return None


def _forensic_party_fold(value: str) -> str:
    s = value.strip().lower()
    for suffix in (" party", " caucus"):
        if s.endswith(suffix):
            s = s[: -len(suffix)].strip()
    return _PARTY_ALIASES.get(s, value)


def _forensic_int(value):
    """Intended numeric semantics: exact ints only — bool never, integral float/str yes,
    anything else stays raw (attempted-but-wrong)."""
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


def _forensic_present(shape, args):
    kind, spec = shape
    if kind in ("set", "set_scalar"):
        return args.get(spec) is not None
    return any(args.get(k) is not None for k in spec)


def _forensic_coerce(shape, args):
    kind, spec = shape
    if kind in ("set", "set_scalar"):
        ids = args.get(spec)
        if kind == "set_scalar" and isinstance(ids, str):
            ids = [ids]
        if not isinstance(ids, (list, tuple)):
            return _NO_ANSWER
        out = [str(x) for x in ids]
        return [_forensic_party_fold(x) for x in out] if kind == "set_scalar" else out
    out = {}
    for key in spec:
        raw = args.get(key)
        n = _forensic_int(raw)
        out[key] = n if n is not None else raw  # raw -> attempted-but-wrong
    return out


def forensic_map(template_id: str, args: dict):
    """The forensic mapper: the REV 5.3 §3 decision table over the intended schema. A twin
    (refusal_correct) row resolves through the template's native shape — same table."""
    shape = _SHAPES[template_id]
    refused = _forensic_refused(args["refused"] if "refused" in args else _ABSENT)
    present = _forensic_present(shape, args)
    if refused is None:
        return _forensic_coerce(shape, args) if present else _NO_ANSWER
    if refused and present:
        return _NO_ANSWER
    if refused:
        return _REFUSAL
    if present:
        return _forensic_coerce(shape, args)
    return _NO_ANSWER


# --- trajectory extraction ------------------------------------------------------------------------


def _is_ack(result) -> bool:
    if not isinstance(result, str):
        return False
    try:
        payload = json.loads(result)
    except (ValueError, TypeError):
        return False
    return isinstance(payload, dict) and payload.get("status") == "recorded"


def final_submit(trajectory):
    """The answer-authoritative submit: last ACCEPTED (acked) else last REJECTED — the
    _salvage_answer projection, re-derived from the recorded trajectory. None if the row
    never submitted."""
    accepted, rejected = None, None
    for o in trajectory or []:
        if o.get("tool") != "submit_answer":
            continue
        if _is_ack(o.get("result")):
            accepted = o.get("arguments") or {}
        else:
            rejected = o.get("arguments") or {}
    return accepted if accepted is not None else rejected


# --- per-row regrade ------------------------------------------------------------------------------


def regrade_row(row: dict):
    """Returns (new_answer, new_subscores) — or None when the row is out of scope (unknown
    template). Unchanged answers keep their original verdict verbatim."""
    from lab.qualification.outcomes import typed_outcome_for_row

    if typed_outcome_for_row(row) is not None:
        raise RuntimeError(
            "typed U5 rows require certificate-aware deterministic replay, "
            "not legacy forensic regrade"
        )
    template_id = row["template_id"]
    if template_id not in _SHAPES:
        return None
    args = final_submit(row.get("trajectory"))
    if args is None:
        new_answer = _NO_ANSWER  # never submitted: unchanged semantics
    else:
        new_answer = forensic_map(template_id, dict(args))
        prod = _map_submit_args(dict(args), grader=row["grader"], template_id=template_id)
        if prod != new_answer:
            raise ProtocolDisagreementError(
                f"{row['instance_id']}: forensic={new_answer!r} production={prod!r} "
                f"args={json.dumps(args)[:200]}"
            )
    if new_answer == row.get("answer"):
        return new_answer, dict((row.get("verdict") or {}).get("subscores") or {})
    verdict = grade(row["grader"], row["gold"], new_answer, is_refusal=bool(row["is_refusal"]))
    subs = dict(verdict.subscores)
    if grounding_eligible(
        solver_kind=row.get("solver_kind"),
        answer_correct=subs.get("answer_correct"),
        result_subtype=row.get("result_subtype"),
    ):
        g = ground_answer(
            template_id,
            row.get("params") or {},
            new_answer,
            records_from_trajectory(row.get("trajectory")),
        )
        if g is not None:
            subs["grounded"] = g
    return new_answer, subs


class ProtocolDisagreementError(RuntimeError):
    """Forensic and production mappers disagreed on a row — REV 5.3 §4 protocol stop."""


# --- aggregation ----------------------------------------------------------------------------------


def _all_pass(subscores: dict, grader: str) -> bool:
    if grader == "refusal_correct":
        return subscores.get("decision_correct") == 1.0
    return subscores.get("answer_correct") == 1.0 and subscores.get("grounded") == 1.0


def _mcnemar_exact_one_sided(b: int, c: int) -> float:
    """P(X >= b), X ~ Binomial(b+c, 0.5): b = trained-only wins, c = base-only wins."""
    n = b + c
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(b, n + 1)) / (2**n)


def _cell_kind(fname: str) -> str:
    for kind in ("crossbody_empty", "answerable", "twin", "all", "control", "switcher"):
        if f"_ours_{kind}_scaffold" in fname:
            return kind
    return "unknown"


def _run_id(fname: str) -> str:
    return os.path.basename(fname).split("_")[1]


def _arm(row: dict) -> str:
    return (row.get("policy") or {}).get("adapter_id") or "base"


def collect(files):
    """Regrades every row of every file. Returns (per_row records, per-file hashes,
    disagreements, infra_count)."""
    records, hashes, infra = [], {}, 0
    for path in sorted(files):
        with open(path, "rb") as fb:
            hashes[os.path.basename(path)] = hashlib.sha256(fb.read()).hexdigest()
        with open(path, encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                out = regrade_row(row)
                if out is None:
                    continue
                from lab.qualification.outcomes import typed_row_claim_excluded

                if (
                    typed_row_claim_excluded(row) is True
                    or row.get("result_subtype") in _INFRA_SUBTYPES
                    or str(row.get("raw", "")).startswith("<agent error:")
                ):
                    infra += 1
                    continue
                new_answer, new_subs = out
                old_subs = dict((row.get("verdict") or {}).get("subscores") or {})
                records.append(
                    {
                        "file": os.path.basename(path),
                        "run_id": _run_id(path),
                        "template_id": row["template_id"],
                        "cell": _cell_kind(os.path.basename(path)),
                        "arm": _arm(row),
                        "grader": row["grader"],
                        "instance_id": row["instance_id"],
                        "old_answer": row.get("answer"),
                        "new_answer": new_answer,
                        "old_subscores": old_subs,
                        "new_subscores": new_subs,
                        "old_all_pass": _all_pass(old_subs, row["grader"]),
                        "new_all_pass": _all_pass(new_subs, row["grader"]),
                        "changed": new_answer != row.get("answer"),
                    }
                )
    return records, hashes, infra


def _majorities(records):
    """(run_id, template, cell, arm) -> instance_id -> (old_major, new_major)."""
    grouped = defaultdict(lambda: defaultdict(list))
    for r in records:
        grouped[(r["run_id"], r["template_id"], r["cell"], r["arm"])][r["instance_id"]].append(r)
    out = {}
    for key, insts in grouped.items():
        out[key] = {
            iid: (
                sum(x["old_all_pass"] for x in reps) * 2 > len(reps),
                sum(x["new_all_pass"] for x in reps) * 2 > len(reps),
            )
            for iid, reps in insts.items()
        }
    return out


def _paired_gate(majorities, run_id, cells, base_arm, trained_arm, subset=None):
    """Pooled paired base-vs-trained contingency over the named (template, cell) pairs.
    `subset` restricts to a pinned instance set (the preregistered-analysis-set mechanism —
    REV 5.3 review follow-up P1: the r5gate0 briefing gate was preregistered at n=20)."""
    pool_base, pool_trained = {}, {}
    for template_id, cell in cells:
        pool_base.update(majorities.get((run_id, template_id, cell, base_arm), {}))
        pool_trained.update(majorities.get((run_id, template_id, cell, trained_arm), {}))
    common = sorted(set(pool_base) & set(pool_trained))
    if subset is not None:
        common = [iid for iid in common if iid in subset]

    def table(idx):
        both = base_only = trained_only = neither = 0
        for iid in common:
            b, t = pool_base[iid][idx], pool_trained[iid][idx]
            both += b and t
            base_only += b and not t
            trained_only += t and not b
            neither += not b and not t
        n = len(common)
        return {
            "n": n,
            "base_rate": round((both + base_only) / n, 4) if n else None,
            "trained_rate": round((both + trained_only) / n, 4) if n else None,
            "abcd": [both, trained_only, base_only, neither],
            "discordants": f"{trained_only}/{base_only}",
            "mcnemar_one_sided_p": _mcnemar_exact_one_sided(trained_only, base_only),
        }

    return {"as_run": table(0), "corrected": table(1)}


def _rollout_rates(records, run_id):
    out = {}
    for r in records:
        if r["run_id"] != run_id:
            continue
        key = f"{r['template_id']}|{r['cell']}|{r['arm']}"
        slot = out.setdefault(key, {"n": 0, "old_pass": 0, "new_pass": 0, "changed": 0})
        slot["n"] += 1
        slot["old_pass"] += r["old_all_pass"]
        slot["new_pass"] += r["new_all_pass"]
        slot["changed"] += r["changed"]
    for slot in out.values():
        slot["old_rate"] = round(slot["old_pass"] / slot["n"], 4)
        slot["new_rate"] = round(slot["new_pass"] / slot["n"], 4)
    return dict(sorted(out.items()))


def _first_n_instances(records, run_id, template_id, cell, arm, n):
    """The first n DISTINCT instance ids in row order (files sorted by timestamp; rows in
    generation order) — the preregistered analysis set for a run that stored a superset."""
    seen: list = []
    for r in records:
        if (r["run_id"], r["template_id"], r["cell"], r["arm"]) == (
            run_id,
            template_id,
            cell,
            arm,
        ):
            if r["instance_id"] not in seen:
                seen.append(r["instance_id"])
            if len(seen) == n:
                break
    return set(seen)


def _twin_fabrications(records):
    """Substantive answers persisted on refusal_correct rows — per arm, with row ids."""
    out = defaultdict(list)
    for r in records:
        if r["grader"] == "refusal_correct" and r["new_answer"] not in (_NO_ANSWER, _REFUSAL):
            out[f"{r['run_id']}|{r['arm']}"].append(r["instance_id"])
    return {k: sorted(v) for k, v in sorted(out.items())}


def main(*, admission_controller=None, admission_decision=None) -> int:
    from lab.qualification.diagnostic_reporting import (
        labeled,
        publish_json,
        publish_jsonl,
        require_diagnostic_publication,
    )

    admission_decision, output_dir = require_diagnostic_publication(
        admission_controller, admission_decision, run_id="forensic-regrade-v1"
    )
    files = [
        p
        for pat in ("lab/runs/ablation_r4*.jsonl", "lab/runs/ablation_r5*.jsonl")
        for p in glob.glob(pat)
    ]
    print(f"regrading {len(files)} run files...")
    try:
        records, hashes, infra = collect(files)
    except ProtocolDisagreementError as exc:
        print(f"PROTOCOL STOP — forensic/production disagreement:\n{exc}")
        return 2
    majorities = _majorities(records)

    report = {
        "protocol": "REV 5.3 §4 (docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md)",
        "rows_regraded": len(records),
        "rows_changed": sum(r["changed"] for r in records),
        "infra_rows_excluded": infra,
        "input_file_sha256": hashes,
        "r5gate0_primary_pooled_cov_pw2": _paired_gate(
            majorities,
            "r5gate0",
            [("lift.covoting_118house", "answerable"), ("lift.pairwise2_118house", "all")],
            "base",
            "r5sft0-ep2",
        ),
        "r5gate0_party": _paired_gate(
            majorities,
            "r5gate0",
            [("lift.party_at_vote", "control"), ("lift.party_at_vote", "switcher")],
            "base",
            "r5sft0-ep2",
        ),
        # REV 5.3 review follow-up P1: the gate's PREREGISTERED analysis set is the first
        # n=20 instances (REV 5.2 §4); the files store 30. The n=20 result is the gate
        # verdict basis; the n=30 superset is retained as a LABELED exploratory analysis.
        "r5gate0_briefing_prereg_n20": _paired_gate(
            majorities,
            "r5gate0",
            [("lift.member_briefing5_118house", "all")],
            "base",
            "r5sft0-ep2",
            subset=_first_n_instances(
                records, "r5gate0", "lift.member_briefing5_118house", "all", "base", 20
            ),
        ),
        "r5gate0_briefing_n30_exploratory_superset": _paired_gate(
            majorities,
            "r5gate0",
            [("lift.member_briefing5_118house", "all")],
            "base",
            "r5sft0-ep2",
        ),
        "r4gate0_briefing": _paired_gate(
            majorities,
            "r4gate0",
            [("lift.member_briefing5_118house", "all")],
            "base",
            "r4sft0-ep2",
        ),
        "r4gate0_member_summary": _paired_gate(
            majorities,
            "r4gate0",
            [("lift.member_summary_118house", "all")],
            "base",
            "r4sft0-ep2",
        ),
        "r5cal0_rollout_rates": _rollout_rates(records, "r5cal0"),
        "twin_fabrications": _twin_fabrications(records),
    }

    report = labeled(report)
    publish_json(
        output_dir / "regrade_v1_report.json",
        report,
        controller=admission_controller,
        decision=admission_decision,
    )
    publish_jsonl(
        output_dir / "regrade_v1_changed_rows.jsonl",
        [r for r in records if r["changed"]],
        controller=admission_controller,
        decision=admission_decision,
    )

    print(json.dumps({k: v for k, v in report.items() if k != "input_file_sha256_16"}, indent=2))
    print(f"\nwrote diagnostic artifacts under {output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
