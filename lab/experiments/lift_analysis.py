"""Paired statistical analysis of a harness-lift matrix run (NON-FROZEN; reads traces only).

Consumes the per-cell trace JSONL named by `manifest_<run_id>.json` (written by
`ablation.run_matrix`) and computes the pre-registered headline: COST + RELIABILITY at accuracy
PARITY. Posture is ESTIMATION-FIRST (CIs are the result; p-values secondary) -- at N<=40 a
non-significant McNemar is near-guaranteed regardless of truth (Card et al. 2020), so we report a
confidence interval + an explicit equivalence margin for every claim.

Stats are hand-rolled (stdlib `math` + `numpy`; NO scipy/statsmodels) so every formula is visible
and pinned to a PUBLISHED oracle in the tests:
  - mcnemar_exact   : two-sided exact binomial on the discordant pairs (McNemar 1947; exact, since
                      b+c < 25 at our N). b=c=0 -> "not applicable" (the ceiling case), pivot to CI.
  - wilson          : score interval for a single proportion (Brown/Cai/DasGupta 2001; never Wald).
  - newcombe_paired : Newcombe (1998) method 10 paired-difference CI -- the PARITY interval.
  - boot_ratio_ci   : paired cluster bootstrap of a cost ratio (resample QUESTIONS, same index both
                      arms; Efron & Tibshirani 1993). THE single primary cost statistic.
Holm is DEFERRED (no family-wise "wins everywhere" claim is registered).

This file is in NEITHER frozen hash.
Run: PYTHONPATH=. uv run python -m lab.experiments.lift_analysis --run-id <id>
"""

import argparse
import ast
import json
import math
import re
from pathlib import Path

import numpy as np

from lab.graders import _match_field
from lab.harness import RUNS_DIR
from lab.harness_frame import MECHANISM_ERROR_TOOL
from lab.manifest import RunManifest
from lab.qualification.models import ExecutionMode
from lab.qualification.store import atomic_write

# Fallback cost proxy ONLY when ResultMessage.total_cost_usd is null (OAuth/subscription). LIST
# prices, USD per token (input, output); verify against current pricing if the proxy ever fires.
# The merged Phase-3 pilots reported real total_cost_usd, so this is insurance, not the main path.
_PRICES = {
    "claude-haiku-4-5": (1.0e-6, 5.0e-6),
    "claude-sonnet-4-6": (3.0e-6, 15.0e-6),
    "claude-opus-4-8": (15.0e-6, 75.0e-6),
    # Round 4 trainees (Tinker per-Mtok menu, snapshot lab/runs/round4_tinker_menu.json,
    # 2026-07-05: prefill/sample). Insurance only — OpenModelSolver sets `cost` directly from
    # its spend meter, so these fire only if a driver row ever lands with cost None.
    "Qwen/Qwen3-8B": (0.13e-6, 0.40e-6),
    "Qwen/Qwen3.5-4B": (0.22e-6, 0.67e-6),
}


# --- stat primitives (PURE; oracle-pinned in tests) ------------------------------------------
def mcnemar_exact(b: int, c: int) -> tuple[float, str]:
    """Two-sided exact-binomial McNemar p on the discordant counts b, c. Returns (p, note).
    b=c=0 -> degenerate (0 discordant pairs); the test is uninformative, pivot to the CI."""
    n = b + c
    if n == 0:
        return 1.0, "degenerate: 0 discordant pairs -- not applicable, pivot to CI"
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5**n)
    return min(1.0, 2.0 * tail), "ok"


def wilson(x: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for x successes in n trials. (0,1) when n=0 (no information)."""
    if n == 0:
        return (0.0, 1.0)
    p = x / n
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    half = (z / d) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, center - half), min(1.0, center + half))


def newcombe_paired(a: int, b: int, c: int, d: int, z: float = 1.96) -> tuple[float, float]:
    """Newcombe (1998) method-10 CI for the paired difference p1 - p2, where the 2x2 is
    [[a (A+B+), b (A+B-)], [c (A-B+), d (A-B-)]] so p1=(a+b)/n is arm A, p2=(a+c)/n is arm B.
    Square-and-add of the two Wilson intervals + the phi-hat correlation correction; degrades
    gracefully at the boundary (non-zero width at p_hat=1)."""
    n = a + b + c + d
    if n == 0:
        return (-1.0, 1.0)
    p1, p2 = (a + b) / n, (a + c) / n
    theta = p1 - p2
    l1, u1 = wilson(a + b, n, z)
    l2, u2 = wilson(a + c, n, z)
    denom = (a + b) * (c + d) * (a + c) * (b + d)
    phi = 0.0 if denom == 0 else (a * d - b * c) / math.sqrt(denom)
    lo = theta - math.sqrt((p1 - l1) ** 2 - 2 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2)
    hi = theta + math.sqrt((u1 - p1) ** 2 - 2 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2)
    return (max(-1.0, lo), min(1.0, hi))


def boot_ratio_ci(
    cost_a, cost_b, n_boot: int = 10000, seed: int = 0
) -> tuple[float, float, float] | None:
    """Paired cluster bootstrap of mean(cost_a)/mean(cost_b): resample QUESTION indices with
    replacement (SAME index set both arms), recompute the ratio, percentile 95% CI. Returns
    (lo, hi, median) or None if there is no usable paired cost data. The bootstrap reflects -- it
    cannot reduce -- the genuine N-driven uncertainty; report median+IQR alongside (skew)."""
    a = np.asarray(cost_a, dtype=float)
    b = np.asarray(cost_b, dtype=float)
    n = len(a)
    if n == 0:
        return None
    rng = np.random.default_rng(seed)
    ratios = np.empty(n_boot)
    drawn = 0
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        mb = b[idx].mean()
        if mb == 0:  # guard div-by-zero on a degenerate resample
            continue
        ratios[drawn] = a[idx].mean() / mb
        drawn += 1
    if drawn == 0:
        return None
    ratios = ratios[:drawn]
    return (
        float(np.percentile(ratios, 2.5)),
        float(np.percentile(ratios, 97.5)),
        float(np.median(ratios)),
    )


# --- model-drift triage (benign SDK sentinel/alias echo vs a genuine foreign-model swap) ------
_DRIFT_RE = re.compile(r"<MODEL_DRIFT requested=(\S+) served=(\[[^\]]*\])>")


def _model_matches(served: str, pinned: str) -> bool:
    """Alias<->dated-snapshot of the SAME model are equivalent (mirrors lab.solvers._model_matches;
    duplicated to avoid importing the SDK-heavy solvers module into the analysis layer)."""
    return served == pinned or served.startswith(pinned + "-") or pinned.startswith(served + "-")


def _benign_drift(row: dict) -> tuple[bool, str | None]:
    """A `model_drift` row is BENIGN iff every REAL served id (dropping `<synthetic>`-style SDK
    sentinels) is the pinned model or its dated snapshot -- i.e. the pinned model DID serve the
    rollout and the guard mis-fired. Returns (is_benign, restored_subtype). Fails CLOSED (not
    benign) if the marker can't be parsed, so a genuine swap can never be reclassified away."""
    m = _DRIFT_RE.search(row.get("raw", "") or "")
    if not m:
        return False, None
    requested = m.group(1)
    try:
        served = ast.literal_eval(m.group(2))
    except (ValueError, SyntaxError):
        return False, None
    real = [s for s in served if s and not s.startswith("<")]
    if not all(_model_matches(s, requested) for s in real):
        return False, None
    # the rollout genuinely completed on the pinned model -> restore its pre-guard subtype the same
    # way solvers.py derived it (sandbox_infra override, else the completion = success).
    infra = any(o.get("error_kind") == "sandbox_infra" for o in row.get("trajectory", []))
    return True, ("sandbox_infra" if infra else "success")


# --- trace loading + hash homogeneity --------------------------------------------------------
def load_run(
    run_id: str,
    runs_dir: Path = RUNS_DIR,
    *,
    manifest_snapshot: RunManifest | None = None,
    input_payloads: dict[Path, bytes] | None = None,
) -> tuple[list[dict], RunManifest]:
    """Load ONLY the cell files the run's manifest enumerates (deterministic provenance, not a
    timestamp glob). Asserts hash-homogeneity across every row: a mixed grading_contract_hash /
    content_hash / dataset_fingerprint means a stale/wrong file slipped in (gold is computed vs a
    MUTATING live DB) -> hard error."""
    manifest = manifest_snapshot or RunManifest.load(run_id, runs_dir)
    rows: list[dict] = []
    for name in manifest.cell_files:
        path = runs_dir / name
        if input_payloads is None:
            lines = path.read_text(encoding="utf-8").splitlines()
        else:
            lines = input_payloads[path.resolve()].decode("utf-8").splitlines()
        rows.extend(json.loads(line) for line in lines if line.strip())
    if not rows:
        raise RuntimeError(
            f"run {run_id!r}: manifest lists no rows ({len(manifest.cell_files)} files)"
        )
    unclassified = [r for r in rows if r.get("result_subtype") == "agent_error_unclassified"]
    if unclassified:
        raise RuntimeError(
            f"run {run_id!r}: {len(unclassified)} UNCLASSIFIED AGENT ERROR rows; refusing to "
            f"exclude or score them (first: {unclassified[0].get('instance_id')})"
        )
    # MODEL-DRIFT: a rollout whose SERVED model is a genuinely DIFFERENT model (a silent alias swap,
    # e.g. a fresh Sonnet) corrupts the comparison -> refuse to analyze until investigated + re-run.
    # But the guard also mis-fires on BENIGN cases: an SDK `<synthetic>` sentinel message, or the
    # dated snapshot of the pinned alias -- there the pinned model DID serve the rollout, so the
    # (correctly graded) row is restored to its true subtype rather than blocking the run. A real
    # foreign model still hard-errors; benign triage fails CLOSED on any unparseable marker.
    drifted = [r for r in rows if r.get("result_subtype") == "model_drift"]
    real_drift = []
    for r in drifted:
        benign, restored = _benign_drift(r)
        if benign:
            r["result_subtype"] = restored
        else:
            real_drift.append(r)
    if real_drift:
        models = {r["policy"]["model"] for r in real_drift}
        raise RuntimeError(
            f"run {run_id!r}: {len(real_drift)} MODEL-DRIFT rollouts (served a FOREIGN model != "
            f"pinned {models}); refusing to analyze -- investigate + re-run the drifted cells."
        )
    sigs = {
        (
            r["grading_contract_hash"],
            r["content_hash"],
            json.dumps(r["dataset_fingerprint"], sort_keys=True),
            # Round 2R: the schema version joins the homogeneity signature — v1/v2 mixing was
            # previously blocked only INCIDENTALLY (the v2 bump also moves the contract hash);
            # assert it directly so the coupling is an invariant, not an accident.
            r.get("trace_schema_version", "v1"),
        )
        for r in rows
    }
    if len(sigs) != 1:
        raise RuntimeError(
            f"run {run_id!r}: {len(sigs)} distinct (contract/content/fingerprint/schema) "
            f"signatures in the loaded rows -- a stale or cross-run file is mixed in; "
            f"refusing to analyze."
        )
    audit_split(rows, manifest)  # leakage audit: dev-tagged runs must contain zero holdout rows
    return rows, manifest


_KNOWN_SPLITS = ("dev", "holdout", "all", None)  # the parent axis' full legal vocabulary


# Bioguide-shaped person ids (real members) — the M9 refusal-audit discriminator; synthetic
# NX-… ids and fabricated name tokens never match.
_BIOGUIDE_RE = re.compile(r"^[A-Z]\d{6}$")


def audit_split(rows: list[dict], manifest) -> None:
    """Round 2R leakage audit, Round 4-extended. For a manifest declaring split in
    {dev, holdout}: every answerable row's member(s) must hash to the declared side under the
    PRE-COMMITTED salt (membership is RE-DERIVED — the params tag alone is generator output,
    not proof), and the params tag must agree. A declared 'all'/None split audits nothing
    (round-1 manifests). Refusal twins are split-exempt (synthetic ids).

    Round 4 (panel fix): the audit FAILS CLOSED — an unrecognized declared value raises instead
    of silently skipping (the old skip meant a run declaring a novel split name audited
    NOTHING, including the existing dev/holdout check). The train/eval sub-split is an
    ORTHOGONAL channel (`train_split`/`train_split_resolved`; lab/experiments/train_split.py):
    when declared, every answerable member must re-derive to dev under the parent salt AND to
    the declared side under the train salt, with `params["train_split"]` agreeing; a mixed
    pair inside a declared run is leakage, not a tag."""
    mparams = getattr(manifest, "params", None) or {}
    resolved: dict = mparams.get("split_resolved") or {}
    fallback = mparams.get("split")
    t_resolved: dict = mparams.get("train_split_resolved") or {}
    t_fallback = mparams.get("train_split")
    for declared in {fallback, *resolved.values()}:
        if declared not in _KNOWN_SPLITS:
            raise RuntimeError(
                f"UNKNOWN SPLIT DECLARATION {declared!r}: the audit has no rule for it and "
                f"refuses to silently skip (fail-closed); legal: {_KNOWN_SPLITS}"
            )
    for declared in {t_fallback, *t_resolved.values()}:
        if declared not in ("train", "eval", None):
            raise RuntimeError(
                f"UNKNOWN TRAIN_SPLIT DECLARATION {declared!r}: fail-closed; "
                f"legal: ('train', 'eval', None)"
            )
    audit_parent = bool(resolved) or fallback in ("dev", "holdout")
    audit_train = bool(t_resolved) or t_fallback in ("train", "eval")
    if not (audit_parent or audit_train):
        return
    from lab.experiments.lift_instances import member_split_bucket  # lazy: salt owner

    offenders = []
    t_offenders = []
    for r in rows:
        params = r.get("params") or {}
        if r.get("is_refusal"):
            # seam-audit M9: the blanket refusal exemption assumed SYNTHETIC ids only, but
            # round-5 twins can carry REAL members (covoting: a real House partner; the
            # crossbody twin is answerable and audits normally). Audit any refusal-row id
            # that has the bioguide shape; synthetic (NX-…) and fabricated-token ids stay
            # exempt — they hash to arbitrary buckets by construction.
            pids = [
                params[k]
                for k in ("person_id", "person_a", "person_b")
                if params.get(k) and _BIOGUIDE_RE.match(str(params[k]))
            ]
            if not pids:
                continue
        else:
            pids = [params[k] for k in ("person_id", "person_a", "person_b") if params.get(k)]
        # Refusal twins carry no split tags by design — for them only the DERIVATION must
        # hold; answerable rows must also carry the agreeing self-describing tag.
        tag_checked = not r.get("is_refusal")
        declared = resolved.get(r.get("template_id"), fallback)
        if declared in ("dev", "holdout"):
            derived = {member_split_bucket(pid) for pid in pids}
            if derived != {declared} or (tag_checked and params.get("split") != declared):
                offenders.append((r.get("instance_id"), sorted(derived), params.get("split")))
        t_declared = t_resolved.get(r.get("template_id"), t_fallback)
        if t_declared in ("train", "eval"):
            from lab.experiments.train_split import member_train_bucket  # lazy: salt owner

            try:
                t_derived = {member_train_bucket(pid) for pid in pids}
            except ValueError:  # a non-dev member inside a train/eval-declared run IS leakage
                t_derived = {"<non-dev>"}
            if t_derived != {t_declared} or (
                tag_checked and params.get("train_split") != t_declared
            ):
                t_offenders.append(
                    (r.get("instance_id"), sorted(t_derived), params.get("train_split"))
                )
    if offenders:
        raise RuntimeError(
            f"SPLIT LEAKAGE: {len(offenders)} answerable rows sit off their manifest-declared "
            f"split side (first 5: {offenders[:5]}) -- the declared set is contaminated; "
            f"do not analyze, do not reuse these instances."
        )
    if t_offenders:
        raise RuntimeError(
            f"TRAIN_SPLIT LEAKAGE: {len(t_offenders)} answerable rows sit off their "
            f"manifest-declared train/eval side (first 5: {t_offenders[:5]}) -- a corpus/gate "
            f"population is contaminated; do not analyze, do not train on these instances."
        )


# APPARATUS failures (sandbox down / OOM / SDK-transport / auth / CREDIT exhaustion) -- NOT a
# capability outcome. Dropped ENTIRELY (not even counted against completion), unlike a `timeout` or
# `error_max_turns` which are legitimate non-completions the agent owns.
_INFRA_SUBTYPES = {"sandbox_infra", "agent_infra"}


# --- pure aggregation helpers (decomposed for testability) ------------------------------------
def _cell_key(row: dict) -> tuple[str, str, str, str | None, str | None]:
    """Round 3: the harness-config hash joins the cell axis so a paired baseline-vs-candidate run
    under ONE run_id keeps its arms separate (pre-round-3 rows have no key -> None; a run's rows
    are hash-homogeneous per arm by construction, so None never mixes with a real hash within a
    template x model x surface cell). Round 4 (panel BLOCKER): `adapter_id` is the FIFTH
    component — a before/after SFT pair shares template+model+surface+config, and without the
    adapter axis pair_by_instance would silently POOL the two arms into one cell and the gate's
    McNemar would run on mixed reps. None on every pre-round-4 row (same precedent as the
    round-3 addition)."""
    return (
        row["template_id"],
        row["policy"]["model"],
        row["policy"]["surface"],
        row["policy"].get("harness_config_hash"),
        row["policy"].get("adapter_id"),
    )


def _is_infra(row: dict) -> bool:
    from lab.qualification.outcomes import typed_row_claim_excluded

    typed = typed_row_claim_excluded(row)
    if typed is not None:
        return typed
    return row.get("result_subtype") in _INFRA_SUBTYPES


def mechanism_crashed(row: dict) -> bool:
    """Round 3 APPARATUS marker: a pre-submit validator raised (fail-open accepted the submit and
    left a sanitized `__mechanism_error__` event in the trajectory). Excluded like infra — a buggy
    candidate mechanism must read as an apparatus failure, never a capability regression."""
    return any(o.get("tool") == MECHANISM_ERROR_TOOL for o in row.get("trajectory", []))


def graded_correct(row: dict) -> bool | None:
    """THE shared per-rollout outcome predicate (Round 3; named in REV 4.8 as the confirmatory
    gate's key). None = excluded (infra / mechanism-crash apparatus); else answer_correct == 1.0
    from the persisted verdict, SUBTYPE-AGNOSTIC: a salvaged exhaustion row with a graded answer
    counts by its grade (the pre-round-3 `_rep_success and correct` predicate would silently
    zero the salvage semantics — three consumers must not disagree on what a salvaged row is).
    Identical to the old predicate on pre-round-3 data: non-success rows there are all NO_ANSWER
    (answer_correct is None -> False either way)."""
    if _is_infra(row) or mechanism_crashed(row):
        return None
    return row["verdict"]["subscores"].get("answer_correct") == 1.0


def _rep_success(row: dict) -> bool:
    from lab.qualification.outcomes import typed_row_completed

    typed = typed_row_completed(row)
    if typed is not None:
        return typed
    return row.get("result_subtype") == "success"


def _rep_correct(row: dict) -> bool:
    # Round 3: delegates to the shared graded_correct predicate (None -> False; excluded rows are
    # dropped in pair_by_instance before reps reach the outcome fold anyway).
    return graded_correct(row) is True


def criteria_correct(row: dict) -> dict[str, float | None] | None:
    """Round 2R dense channel (ANALYSIS-SIDE this round; record-level fields are the round-3
    bump): per-field correctness for a `fields`-grader row, decomposed from the PERSISTED
    gold/answer with the grader's own per-field equality (graders._match_field — no second ==).

    Encoding: 1.0 correct / 0.0 wrong / None unanswered — the None check runs BEFORE dispatch
    (an omitted field coerces to None, and _match_field(gold_int, None) would return a false
    "wrong"; unanswered is a DIFFERENT training signal from wrong). Whole-row None when the row
    is not per-field decomposable: non-fields grader, ineligible (answer_correct is None — the
    refusal / over-refusal / format-fail population), or a non-dict answer.

    Dense↔sparse tie (property-tested): for a coerced answer (key-set == gold's, guaranteed by
    solvers.coerce building from GOLD_KEYS), all fields == 1.0 ⟺ answer_correct == 1.0. A
    key-set MISMATCH row (impossible via coerce) grades answer_correct=0 while missing fields
    decompose to None — the property holds only over the coerced population."""
    if row.get("grader") != "fields":
        return None
    if row["verdict"]["subscores"].get("answer_correct") is None:
        return None
    gold, answer = row.get("gold"), row.get("answer")
    if not isinstance(gold, dict) or not gold or not isinstance(answer, dict):
        return None
    return {
        k: (None if answer.get(k) is None else float(_match_field(gv, answer.get(k))))
        for k, gv in gold.items()
    }


def pooled_criterion_rate(rows: list[dict]) -> tuple[float | None, int]:
    """The dense metric (the future hill-climb objective; all-pass stays the sparse headline).
    Numerator: fields == 1.0. Denominator: ALL fields of every decomposable row — None
    (unanswered) counts AGAINST, so strategic field-omission is never cheaper than a wrong
    attempt (pre-registered in REV 4.7). Returns (rate | None, n_fields)."""
    passed = total = 0
    for r in rows:
        crit = criteria_correct(r)
        if crit is None:
            continue
        total += len(crit)
        passed += sum(1 for v in crit.values() if v == 1.0)
    return (passed / total if total else None), total


def pair_by_instance(
    rows: list[dict],
) -> dict[tuple[str, str, str, str | None], dict[str, list[dict]]]:
    """cells[(template, model, surface, config_hash)][instance_id] -> [rep rows]. ANSWERABLE arm
    only (the refusal twins are filtered before cells run in run_ablation; split on the row's
    is_refusal field, never an id substring). Round 3: mechanism-crash rows drop with the
    apparatus failures — a buggy candidate is never scored against the model."""
    cells: dict[tuple[str, str, str, str | None], dict[str, list[dict]]] = {}
    for r in rows:
        if r.get("is_refusal") or _is_infra(r) or mechanism_crashed(r):
            continue  # drop refusal twins + apparatus failures (infra / mechanism crash) entirely
        cells.setdefault(_cell_key(r), {}).setdefault(r["instance_id"], []).append(r)
    return cells


def instance_outcome(reps: list[dict]) -> dict:
    """Aggregate one instance's k reps in one cell. Majority-vote correctness (strict majority;
    a post-exclusion tie -> INCORRECT, the conservative rule). `cond_correct` is None when no rep
    succeeded (the instance is then outside the conditional/paired population)."""
    total = len(reps)
    successes = [r for r in reps if _rep_success(r)]
    n_succ = len(successes)
    cond_correct = None
    if successes:
        c = sum(_rep_correct(r) for r in successes)
        cond_correct = c > n_succ / 2  # strict majority; 1-1 tie -> False (incorrect)
    itt_c = sum(1 for r in reps if _rep_correct(r))  # non-success reps count as wrong
    itt_correct = itt_c > total / 2
    flipped = (0 < sum(_rep_correct(r) for r in successes) < n_succ) if n_succ >= 2 else None
    return {
        "total": total,
        "n_succ": n_succ,
        "cond_correct": cond_correct,
        "itt_correct": itt_correct,
        "flipped": flipped,
    }


def build_2x2(out_a: dict[str, dict], out_b: dict[str, dict], *, key: str) -> tuple[int, ...]:
    """The paired 2x2 (a,b,c,d) for arm A vs arm B over their COMMON instances, using per-instance
    outcome field `key` ("cond_correct" -> conditional/complete-case population only; "itt_correct"
    -> the full intent-to-treat population). a=A+B+, b=A+B-, c=A-B+, d=A-B-."""
    common = set(out_a) & set(out_b)
    a = b = c = d = 0
    for iid in common:
        ca, cb = out_a[iid][key], out_b[iid][key]
        if key == "cond_correct" and (ca is None or cb is None):
            continue  # conditional: only instances BOTH arms answered (>=1 success rep)
        ca, cb = bool(ca), bool(cb)
        if ca and cb:
            a += 1
        elif ca and not cb:
            b += 1
        elif not ca and cb:
            c += 1
        else:
            d += 1
    return a, b, c, d


def rollout_cost(row: dict) -> tuple[float | None, str]:
    """A rollout's cost: real `total_cost_usd` if present, else a token x list-price proxy, else
    missing. Returns (cost, source) where source in {real, proxy, missing}."""
    c = row.get("cost")
    if c is not None:
        return float(c), "real"
    it, ot = row.get("input_tokens"), row.get("output_tokens")
    price = _PRICES.get(row["policy"]["model"])
    if it is not None and ot is not None and price is not None:
        return it * price[0] + ot * price[1], "proxy"
    return None, "missing"


def instance_cost(reps: list[dict]) -> float | None:
    """Per-instance cost = mean of the reps' usable rollout costs; None if every rep is missing."""
    vals = [c for c, _src in (rollout_cost(r) for r in reps) if c is not None]
    return sum(vals) / len(vals) if vals else None


def cost_vectors(
    inst_reps_a: dict[str, list[dict]], inst_reps_b: dict[str, list[dict]]
) -> tuple[list[float], list[float], float]:
    """PAIRWISE-aligned per-instance cost vectors for two arms over their common instances: an
    instance is kept ONLY if BOTH arms have a usable cost (else the shared-index bootstrap is
    meaningless). Returns (cost_a, cost_b, coverage) where coverage = kept / common."""
    common = sorted(set(inst_reps_a) & set(inst_reps_b))
    ca: list[float] = []
    cb: list[float] = []
    for iid in common:
        x, y = instance_cost(inst_reps_a[iid]), instance_cost(inst_reps_b[iid])
        if x is not None and y is not None:
            ca.append(x)
            cb.append(y)
    coverage = (len(ca) / len(common)) if common else 0.0
    return ca, cb, coverage


def _classify_row(row: dict) -> str:
    """The 3-rate + error partition for ONE rollout, mirroring ablation.classify (read from the
    persisted verdict/subtype rather than the live flag). Round 3 grade-on-answer: a SALVAGED
    exhaustion row (non-success subtype, format_valid==1.0) buckets by its grade, never as
    `errored`. Identical on pre-round-3 data (non-success rows there are all NO_ANSWER,
    format_valid==0.0 -> `errored` as before)."""
    sub = row["verdict"]["subscores"]
    if not _rep_success(row) and sub.get("format_valid") != 1.0:
        return "errored"
    if sub.get("format_valid") == 0.0:
        return "format_fail"
    # seam-audit M2 (the D12 branch, ported from ablation.classify): for a REFUSAL twin the
    # decision IS the answer — a correct refusal has no answer_correct to consult, and a
    # substantive answer is a FABRICATION (trust-fatal), not over_refusal. Without this
    # branch the first twin summary through here silently inverts the trust buckets.
    if row.get("is_refusal"):
        return "correct" if sub.get("decision_correct") == 1.0 else "hallucination"
    if sub.get("decision_correct") == 0.0:
        return "over_refusal"
    return "correct" if sub.get("answer_correct") == 1.0 else "hallucination"


def arm_summary(inst_reps: dict[str, list[dict]]) -> dict:
    """Per-arm reliability + 3-rate over a cell's instances/rollouts: completion rate (gradeable
    rollouts / total, Wilson CI), flip-rate (non-unanimous answered instances / N), per-rollout
    bucket counts, and a cost-source tally."""
    rollouts = [r for reps in inst_reps.values() for r in reps]
    total = len(rollouts)
    gradeable = sum(_rep_success(r) for r in rollouts)
    outs = [instance_outcome(reps) for reps in inst_reps.values()]
    flippable = [o for o in outs if o["flipped"] is not None]
    buckets: dict[str, int] = {}
    for r in rollouts:
        buckets[_classify_row(r)] = buckets.get(_classify_row(r), 0) + 1
    sources: dict[str, int] = {}
    for r in rollouts:
        _c, src = rollout_cost(r)
        sources[src] = sources.get(src, 0) + 1
    return {
        "n_instances": len(inst_reps),
        "rollouts": total,
        "completion": gradeable / total if total else 0.0,
        "completion_ci": wilson(gradeable, total),
        "flip_rate": (sum(o["flipped"] for o in flippable) / len(flippable)) if flippable else 0.0,
        "buckets": buckets,
        "cost_sources": sources,
    }


# --- orchestration ----------------------------------------------------------------------------
def _comparisons(
    arms: set[tuple[str, str, str | None, str | None]],
) -> list[tuple[str, tuple, tuple]]:
    """The arm-pairs to report, driven by which (model, surface, config_hash) cells are present
    (robust to a smoke subset). Lift (secondary, model held fixed): m/ours vs m/web. Punch-up
    (primary family): m/ours vs opus/web (F+T). Each emitted only if BOTH arms ran.

    NOT config-aware beyond holding it FIXED within a pair (ours-vs-web compared under the SAME
    harness identity; pre-round-3 rows pair at config None, so old-run reanalysis is unchanged).
    The Round-3 paired baseline-vs-candidate McNemar does NOT route through here — the loop
    harness calls build_2x2 on the two config cells directly. Round 4: ADAPTER-tagged arms
    (trained checkpoints) likewise never route through here — the SFT/RL gate calls build_2x2 on
    the (base, adapter) cell pair directly; only base-model arms (adapter None) are auto-paired,
    with the adapter component held at None in the emitted keys."""
    out: list[tuple[str, tuple, tuple]] = []
    base_arms = {a for a in arms if a[3] is None}
    model_cfgs = sorted({(m, c) for m, _s, c, _a in base_arms}, key=lambda mc: (mc[0], mc[1] or ""))
    for m, c in model_cfgs:
        sh, st = (m, "ours", c, None), (m, "web", c, None)
        ft = ("claude-opus-4-8", "web", c, None)
        if sh in base_arms and st in base_arms:
            out.append(("lift_SH_vs_ST", sh, st))
        if sh in base_arms and ft in base_arms and sh != ft:
            out.append(("punchup_SH_vs_FT", sh, ft))
    return out


def _pair_report(cells, template, arm_a, arm_b, *, delta, n_boot, seed) -> dict:
    """All metrics for one (arm_a vs arm_b) comparison within a template."""
    reps_a = cells[(template, *arm_a)]
    reps_b = cells[(template, *arm_b)]
    out_a = {i: instance_outcome(r) for i, r in reps_a.items()}
    out_b = {i: instance_outcome(r) for i, r in reps_b.items()}
    # set-equality is the design invariant (instances generated once, reused); report any singleton.
    only_a, only_b = set(out_a) - set(out_b), set(out_b) - set(out_a)
    cond = build_2x2(out_a, out_b, key="cond_correct")
    itt = build_2x2(out_a, out_b, key="itt_correct")
    ca, cb, cov = cost_vectors(reps_a, reps_b)
    boot = boot_ratio_ci(cb, ca, n_boot=n_boot, seed=seed)  # ratio = B/A (>1 => arm A cheaper)
    med = float(np.median(np.asarray(cb) / np.asarray(ca))) if ca else None
    cond_ci = newcombe_paired(*cond)
    itt_ci = newcombe_paired(*itt)
    return {
        # a None config element is DROPPED from the serialized arm (pre-round-3 reanalysis stays
        # byte-identical: ["claude-haiku-4-5", "ours"], not [..., null]); config'd arms carry it.
        "arm_a": [x for x in arm_a if x is not None],
        "arm_b": [x for x in arm_b if x is not None],
        "singletons": {"only_a": sorted(only_a), "only_b": sorted(only_b)},
        "conditional": {
            "table_abcd": list(cond),
            "mcnemar_p": mcnemar_exact(cond[1], cond[2]),
            "diff_ci_A_minus_B": cond_ci,
            "parity_within_delta": abs(cond_ci[0]) <= delta and abs(cond_ci[1]) <= delta,
        },
        "itt": {
            "table_abcd": list(itt),
            "mcnemar_p": mcnemar_exact(itt[1], itt[2]),
            "diff_ci_A_minus_B": itt_ci,
        },
        "cost_ratio_B_over_A": {  # >1 => arm A (the ours/harness arm) is cheaper
            "bootstrap_ci_median": boot,
            "per_instance_median": med,
            "pairwise_coverage": cov,
            "n_paired": len(ca),
        },
        "delta": delta,
    }


def _analysis_authority(
    decision, manifest, rows: list[dict], *, run_id: str, runs_dir: Path
) -> dict:
    """Prove the admitted analyzer is consuming rows from the admitted production lineage."""
    request = decision.request
    if decision.diagnostic_only or request.execution_mode != ExecutionMode.PRODUCTION:
        raise RuntimeError("confirmatory analysis requires a production admission decision")
    if request.run_id != run_id:
        raise RuntimeError("analysis run_id differs from its admission decision")
    if manifest.execution_mode != ExecutionMode.PRODUCTION:
        raise RuntimeError("confirmatory analysis rejected a diagnostic or neutral manifest")
    if manifest.experiment_spec_hash != request.experiment_spec_hash:
        raise RuntimeError("source and analysis experiment-spec identities disagree")

    requested = {
        f"{item.component.kind.value}:{item.component.name}@{item.component.version}": (
            item.record.sha256
        )
        for item in request.components
    }
    source_records = dict(manifest.qualification_record_hashes)
    if not source_records:
        raise RuntimeError("source manifest has no qualification record binding")
    moved = {
        key: (digest, requested.get(key))
        for key, digest in source_records.items()
        if requested.get(key) != digest
    }
    if moved:
        raise RuntimeError(f"source qualification record is absent or moved: {moved}")
    generation_digest = manifest.resolved_qualification_closure_hash
    if generation_digest is None:
        raise RuntimeError("source manifest lacks its generation authorization digest")
    for row in rows:
        if row.get("execution_mode") != ExecutionMode.PRODUCTION.value:
            raise RuntimeError("confirmatory analysis rejected a diagnostic or neutral trace")
        if row.get("admission_digest") != generation_digest:
            raise RuntimeError(f"trace admission authority mismatch for {row.get('instance_id')!r}")
    return {
        "execution_mode": ExecutionMode.PRODUCTION.value,
        "analysis_only": True,
        "claim_eligible": False,
        "analysis_admission_digest": decision.authorization_digest,
        "analysis_component_record_hashes": requested,
        "source_generation_authorization_digest": generation_digest,
        "source_manifest_authority_binding_hash": (manifest.qualification_authority_binding_hash),
        "experiment_spec_hash": manifest.experiment_spec_hash,
    }


def analyze(
    run_id: str,
    runs_dir: Path = RUNS_DIR,
    *,
    delta: float = 0.10,
    n_boot: int = 10000,
    bootstrap_seed: int = 0,
    admission_controller=None,
    admission_decision=None,
    coverage_registry_paths=None,
) -> dict:
    """The full report: load the run, group into cells, and per template emit per-arm summaries +
    the lift/punch-up comparisons. Writes a self-describing lift_analysis_<run_id>.json."""
    from lab.qualification.admission import (
        AdmissionPurpose,
        admitted_output_dir,
        enforce_admission,
        snapshot_manifest_artifacts,
    )

    active_admission = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
    )
    manifest_snapshot = input_payloads = None
    if active_admission is not None:
        manifest_snapshot, input_payloads = snapshot_manifest_artifacts(
            admission_controller,
            active_admission,
            RunManifest.path_for(run_id, runs_dir),
        )
    rows, manifest = load_run(
        run_id,
        runs_dir,
        manifest_snapshot=manifest_snapshot,
        input_payloads=input_payloads,
    )
    qualification_health = None
    if active_admission is not None:
        from lab.qualification.health import (
            ExpectedPopulationProtocol,
            audit_qualified_payloads,
            training_authority_from_snapshot,
        )

        if coverage_registry_paths is None:
            raise RuntimeError("qualified analysis requires U6 replay authority paths")
        if not manifest.expected_population_file or not manifest.first_row_event_file:
            raise RuntimeError(
                "qualified analysis requires a frozen population and first-row event"
            )
        expected_path = (runs_dir / manifest.expected_population_file).resolve()
        event_path = (runs_dir / manifest.first_row_event_file).resolve()
        expected_bytes = input_payloads[expected_path]
        first_row_bytes = input_payloads[event_path]
        protocol = ExpectedPopulationProtocol.model_validate_json(expected_bytes)
        special = {manifest.expected_population_file, manifest.first_row_event_file}
        file_payloads = {
            name: input_payloads[(runs_dir / name).resolve()]
            for name in [
                *manifest.cell_files,
                *(name for name, _digest in manifest.artifact_file_hashes),
            ]
            if name not in special
        }
        (
            training_inventory_bytes,
            training_corpus_manifest_payloads,
            training_corpus_payloads,
            semantic_payloads,
        ) = training_authority_from_snapshot(protocol, file_payloads)
        qualification_health = audit_qualified_payloads(
            manifest=manifest,
            file_payloads=file_payloads,
            expected_population_bytes=expected_bytes,
            first_row_event_bytes=first_row_bytes,
            training_exposure_inventory_bytes=training_inventory_bytes,
            training_corpus_manifest_payloads=training_corpus_manifest_payloads,
            training_corpus_payloads=training_corpus_payloads,
            semantic_ledger_payloads=semantic_payloads,
            coverage_registry_paths=coverage_registry_paths,
            admission_controller=admission_controller,
            admission_decision=active_admission,
        )
        if not qualification_health.healthy or qualification_health.diagnostic_only:
            raise RuntimeError(
                "qualified analysis rejected failed replay/population health: "
                f"{qualification_health.breaches}"
            )
    authority = (
        _analysis_authority(active_admission, manifest, rows, run_id=run_id, runs_dir=runs_dir)
        if active_admission is not None
        else {"analysis_only": True, "claim_eligible": False}
    )
    cells = pair_by_instance(rows)
    templates = sorted({k[0] for k in cells})
    report: dict = {
        "run_id": run_id,
        "prereg_doc_sha": manifest.prereg_doc_sha,
        "grading_contract_hash": rows[0]["grading_contract_hash"],
        "content_hash": rows[0]["content_hash"],
        "dataset_fingerprint": rows[0]["dataset_fingerprint"],
        "rollout_seed": manifest.rollout_seed,
        "bootstrap_seed": bootstrap_seed,
        "delta": delta,
        "templates": {},
    }
    report.update(authority)
    if qualification_health is not None:
        from lab.qualification.canonical import sha256_bytes

        report["qualification_health_sha256"] = sha256_bytes(
            qualification_health.canonical_bytes()
        )
        report["qualification_health"] = qualification_health.model_dump(mode="json")
    if active_admission is not None:
        manifest_uri = (
            RunManifest.path_for(run_id, runs_dir)
            .resolve()
            .relative_to(admission_controller.workspace_root.resolve())
            .as_posix()
        )
        manifest_refs = [
            item for item in active_admission.request.input_artifacts if item.uri == manifest_uri
        ]
        if len(manifest_refs) != 1:
            raise RuntimeError("analysis authority lacks one exact source-manifest identity")
        report["source_manifest_sha256"] = manifest_refs[0].sha256
    for template in templates:
        # arm = (model, surface, config_hash, adapter_id); labels append hash8/adapter only when
        # present, so pre-round-3 reanalysis emits byte-identical arm keys ("haiku|ours").
        arms = {k[1:] for k in cells if k[0] == template}
        arms_sorted = sorted(arms, key=lambda a: (a[0], a[1], a[2] or "", a[3] or ""))
        report["templates"][template] = {
            "arms": {
                (f"{m}|{s}" + (f"|{c[:8]}" if c else "") + (f"|{ad}" if ad else "")): arm_summary(
                    cells[(template, m, s, c, ad)]
                )
                for m, s, c, ad in arms_sorted
            },
            "comparisons": [
                {
                    "kind": kind,
                    **_pair_report(
                        cells, template, a, b, delta=delta, n_boot=n_boot, seed=bootstrap_seed
                    ),
                }
                for kind, a, b in _comparisons(arms)
            ],
        }
    output_dir = (
        admitted_output_dir(
            admission_controller,
            active_admission,
            purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        )
        if active_admission is not None
        else runs_dir
    )
    out_path = output_dir / f"lift_analysis_{run_id}.json"
    if active_admission is not None:
        enforce_admission(
            admission_controller,
            active_admission,
            purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        enforce_admission(
            admission_controller,
            active_admission,
            purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        )
    atomic_write(out_path, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    return report


def _pct(x: float) -> str:
    return f"{100 * x:5.1f}%"


def _print_report(report: dict) -> None:
    print(f"\n=== LIFT ANALYSIS [{report['run_id']}] (delta={report['delta']}) ===")
    print(
        f"  prereg={report['prereg_doc_sha']} contract={report['grading_contract_hash'][:12]} "
        f"content={report['content_hash'][:12]} boot_seed={report['bootstrap_seed']}"
    )
    for template, t in report["templates"].items():
        print(f"\n  [{template}]")
        for arm, s in t["arms"].items():
            print(
                f"    {arm:28} compl={_pct(s['completion'])} flip={_pct(s['flip_rate'])} "
                f"buckets={s['buckets']} cost_src={s['cost_sources']}"
            )
        for cmp in t["comparisons"]:
            a, b = "|".join(cmp["arm_a"]), "|".join(cmp["arm_b"])
            cd = cmp["conditional"]
            cr = cmp["cost_ratio_B_over_A"]
            boot = cr["bootstrap_ci_median"]
            boot_s = f"{boot[2]:.2f}x [{boot[0]:.2f}, {boot[1]:.2f}]" if boot else "n/a"
            ci = cd["diff_ci_A_minus_B"]
            print(f"    {cmp['kind']}: {a} vs {b}")
            print(
                f"      acc(cond) 2x2={cd['table_abcd']} mcnemar_p={cd['mcnemar_p'][0]:.3f} "
                f"diff_CI=[{ci[0]:+.3f},{ci[1]:+.3f}] parity<=d={cd['parity_within_delta']}"
            )
            print(
                f"      cost ratio(B/A) bootstrap={boot_s} (>1 => {a} cheaper) "
                f"coverage={_pct(cr['pairwise_coverage'])} n={cr['n_paired']}"
            )
            if cmp["singletons"]["only_a"] or cmp["singletons"]["only_b"]:
                print(f"      WARNING singleton instances (not paired): {cmp['singletons']}")


def main(argv=None) -> int:
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    p = argparse.ArgumentParser(description="Paired analysis of a harness-lift matrix run")
    p.add_argument("--run-id", required=True)
    p.add_argument("--delta", type=float, default=0.10, help="parity equivalence margin")
    p.add_argument("--bootstrap-iters", type=int, default=10000)
    p.add_argument("--bootstrap-seed", type=int, default=0)
    p.add_argument("--coverage-root", type=Path, required=True)
    p.add_argument("--coverage-bundle", type=Path, required=True)
    p.add_argument("--coverage-store", type=Path, required=True)
    args = p.parse_args(argv)
    from lab.qualification.admission import AdmissionPurpose, admitted_output_dir
    from lab.qualification.operator import load_operator_context

    controller, decision = load_operator_context(
        expected_purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS
    )
    from lab.qualification.coverage import CoverageRegistryPaths
    from lab.qualification.health import U5_PREDECESSOR_COMMIT

    coverage_paths = CoverageRegistryPaths(
        root_path=args.coverage_root,
        bundle_path=args.coverage_bundle,
        store_path=args.coverage_store,
        repo=Path(__file__).resolve().parents[2],
        authority_commit=U5_PREDECESSOR_COMMIT,
    )
    runs_dir = admitted_output_dir(
        controller, decision, purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS
    )
    report = analyze(
        args.run_id,
        runs_dir=runs_dir,
        delta=args.delta,
        n_boot=args.bootstrap_iters,
        bootstrap_seed=args.bootstrap_seed,
        admission_controller=controller,
        admission_decision=decision,
        coverage_registry_paths=coverage_paths,
    )
    _print_report(report)
    print(f"\n  wrote {runs_dir / f'lift_analysis_{args.run_id}.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
