"""WALLED harness frame (Round 3): the versioned HarnessConfig identity + the pre-submit
interceptor state machine, its fail-open wrapper, and the feedback leak-guard.

WALL STATUS — read this before editing. This file is in NEITHER frozen hash (lab/harness.py is
the frozen run chokepoint; the name adjacency is deliberate vocabulary, not shared status) but it
IS manifest module-hashed AND walled against the autonomous evolution loop: the loop's only
editable surface is lab/harness_mechanisms.py (registry entries — pure functions). Everything
that CONSTRAINS a mechanism (rejection budget, fail-open containment, feedback guard, the state
machine itself) lives HERE, so a candidate edit can never weaken its own guardrails. Humans edit
this file between loop sessions only; the loop pre-flight pins these bytes at session start.

Decision convention: a mechanism — and intercept_submit — returns None = ACCEPT, or a feedback
string = REJECT (bounded retry). Feedback may carry per-field match/mismatch language and a retry
license ONLY: never values, counts, digits, or method hints. The guard runs at RUNTIME on every
emitted string; a violation FAILS OPEN as a mechanism error (the string never reaches the agent).
Mechanisms can never rewrite the submitted payload — accept/reject is the whole channel.
"""

import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_LAB_DIR = Path(__file__).resolve().parent

# Same tokens as the SUBMIT_SCHEMAS leak-guard test (tests/test_lab/test_answer_spec.py) — the
# feedback channel is held to the schema-description standard: quantity words, method words, and
# derived VALUES must never flow agent-ward through the harness.
FORBIDDEN_FEEDBACK_TOKENS = ("min(", "minority", "majority", "same way", "closest")

# Trajectory-event marker for a crashed validator. Uses the OBSERVATION key convention
# ({"tool": ...}, solvers.py) so trajectory scans see it; grounding's parser allowlist ignores it.
MECHANISM_ERROR_TOOL = "__mechanism_error__"

# JSON scalars only: MechanismSpec params must round-trip json.dumps AND hash() at construction,
# not fail lazily mid-run once the config is embedded in every trace row's policy.
_SCALAR_TYPES = (str, int, float, bool, type(None))

_CONFIG_ID_RE = re.compile(r"[a-z0-9-]+")  # filename-safe: "_" is the cell-file field separator


@dataclass(frozen=True)
class MechanismSpec:
    """One registered mechanism + its params. `params` is a canonical tuple of (key, scalar)
    pairs — unique keys, sorted — so equal configs hash equal regardless of authoring order.
    Build via `MechanismSpec.make(name, **params)`; direct construction validates the same."""

    name: str
    params: tuple[tuple[str, Any], ...] = ()

    def __post_init__(self) -> None:
        keys = [k for k, _v in self.params]
        if keys != sorted(set(keys)):
            raise ValueError(f"MechanismSpec params keys must be unique and sorted: {keys!r}")
        for k, v in self.params:
            if not isinstance(k, str):
                raise TypeError(f"param key {k!r} is not a str")
            if not isinstance(v, _SCALAR_TYPES):
                raise TypeError(f"param {k}={v!r}: JSON scalars only (no lists/dicts/objects)")
            if isinstance(v, float) and not math.isfinite(v):
                raise ValueError(f"param {k}={v!r}: NaN/inf breaks canonical JSON hashing")

    @classmethod
    def make(cls, name: str, **params) -> "MechanismSpec":
        return cls(name=name, params=tuple(sorted(params.items())))


@dataclass(frozen=True)
class HarnessConfig:
    """The hashed harness identity the loop mutates (via harness_mechanisms.py entries) and every
    trace row is attributed to. Deliberately minimal (panel): slots grow in the between-session
    human edit that first needs them — a reserved field in a hashed identity object is dead weight
    that still moves the hash. (min_retry_headroom_s was exactly such an edit: added at iteration
    2 after screen r3screen1 measured the late-rejection/cap interaction; every config hash moved
    once, journaled.)"""

    config_id: str  # human label; EXCLUDED from the hash (renaming != a new mechanism)
    pre_submit_validators: tuple[MechanismSpec, ...] = ()
    max_rejections: int = 2  # total rejections per episode; identical resubmits consume it
    # BUDGET-AWARE REJECTION (iteration 2): skip rejecting when fewer than this many wall-clock
    # seconds remain — a rejection the agent has no time to act on converts a graded answer into
    # a cap-riding retry (r3screen1: 6/10 firings burned to the 450s wall; salvage kept the
    # original answers, so the cost was pure wall-clock + cost-telemetry). 0.0 = feature off.
    min_retry_headroom_s: float = 0.0
    # METHOD SCAFFOLDS (iteration 4 slot, added after r3-auto-1 surfaced it): registered
    # functions of TEMPLATE_ID ONLY -> static method-recipe text appended to the system prompt.
    # Attacks the failure mode the verify-retry class cannot (systematic method bugs: ~29%
    # per-fire correction across three feedback variants). Integrity: a scaffold is fixed at
    # config-authoring time and never sees the instance — it cannot leak gold by construction;
    # its content must restate/operationalize ONLY task-public material (prompt definitions,
    # tool docs). The rejection-feedback leak guard does NOT apply to this static channel.
    method_scaffolds: tuple[MechanismSpec, ...] = ()

    def __post_init__(self) -> None:
        if not _CONFIG_ID_RE.fullmatch(self.config_id):
            raise ValueError(
                f"config_id {self.config_id!r} must match [a-z0-9-]+ (it lands in cell filenames "
                f"where '_' separates fields)"
            )
        if not isinstance(self.max_rejections, int) or self.max_rejections < 0:
            raise ValueError(f"max_rejections must be an int >= 0, got {self.max_rejections!r}")
        h = self.min_retry_headroom_s
        if not isinstance(h, int | float) or isinstance(h, bool) or not math.isfinite(h) or h < 0:
            raise ValueError(f"min_retry_headroom_s must be a finite number >= 0, got {h!r}")
        for spec in self.pre_submit_validators + self.method_scaffolds:
            if not isinstance(spec, MechanismSpec):
                raise TypeError(f"mechanism slot entries must be MechanismSpec: {spec!r}")


BASELINE = HarnessConfig(config_id="baseline")


def canonical_dict(cfg: HarnessConfig) -> dict:
    """The hash payload: semantics only. config_id is EXCLUDED (identity = what the harness DOES;
    a rename is not a new harness). Pure dict of JSON scalars by construction."""
    return {
        "pre_submit_validators": [
            {"name": s.name, "params": {k: v for k, v in s.params}}
            for s in cfg.pre_submit_validators
        ],
        "max_rejections": cfg.max_rejections,
        "min_retry_headroom_s": float(cfg.min_retry_headroom_s),
        "method_scaffolds": [
            {"name": s.name, "params": {k: v for k, v in s.params}} for s in cfg.method_scaffolds
        ],
    }


def config_hash(cfg: HarnessConfig) -> str:
    """sha256 over the pinned canonical JSON form. Two semantically equal configs hash equal
    regardless of param authoring order (MechanismSpec sorts) or config_id."""
    payload = json.dumps(
        canonical_dict(cfg), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def mechanisms_module_hash() -> str:
    """sha256 of lab/harness_mechanisms.py bytes (content-normalized like every lab hash — see
    trace.normalized_file_bytes) — the SAME value manifest.module_hashes stamps. Carried per-row
    in policy so a trace row resolves to the exact mechanism CODE that produced it even when its
    cell file travels without the manifest (config hash alone is ambiguous across a
    re-run-after-fix: same config, different bytes)."""
    from lab.trace import normalized_file_bytes

    return hashlib.sha256(normalized_file_bytes(_LAB_DIR / "harness_mechanisms.py")).hexdigest()


def feedback_violation(text: str) -> str | None:
    """The runtime leak-guard: why this feedback string may NOT reach the agent (None = clean).
    Digits are banned outright — per-field booleans and a retry license need none, and every
    derived VALUE is made of them."""
    if any(ch.isdigit() for ch in text):
        return "feedback contains digits (derived values are made of digits)"
    low = text.lower()
    for tok in FORBIDDEN_FEEDBACK_TOKENS:
        if tok in low:
            return f"feedback contains forbidden token {tok!r}"
    return None


def sanitize_error(exc: Exception, limit: int = 200) -> str:
    """A crash-event payload SAFE for the trajectory: observations are serialized into
    observations.json and mounted into the run_python sandbox, so a raw exception string carrying
    recomputed counts would be agent-readable — bypassing the feedback guard entirely. Digits are
    masked, forbidden tokens removed, length bounded."""
    msg = re.sub(r"\d", "#", str(exc))
    for tok in FORBIDDEN_FEEDBACK_TOKENS:
        msg = re.sub(re.escape(tok), "…", msg, flags=re.IGNORECASE)
    if len(msg) > limit:
        msg = msg[:limit] + "…"
    return f"<mechanism error: {type(exc).__name__}: {msg}>"


# A resolved validator: (spec, fn) where fn(template_id, args, observations) -> str | None.
ResolvedValidator = tuple[MechanismSpec, Callable[[str, dict, list], "str | None"]]


def resolve_validators(cfg: HarnessConfig) -> tuple[ResolvedValidator, ...]:
    """Resolve every MechanismSpec against the registry AT SOLVER CONSTRUCTION — an unregistered
    name fails before any rollout spends a turn, never mid-run. Params are bound here via a
    closure so the runtime call signature stays (template_id, args, observations)."""
    from lab.harness_mechanisms import MECHANISM_REGISTRY  # loop-editable registry, walled frame

    resolved: list[ResolvedValidator] = []
    for spec in cfg.pre_submit_validators:
        if spec.name not in MECHANISM_REGISTRY:
            raise KeyError(
                f"harness config {cfg.config_id!r} references unregistered mechanism "
                f"{spec.name!r}; registered={sorted(MECHANISM_REGISTRY)}"
            )
        factory = MECHANISM_REGISTRY[spec.name]
        resolved.append((spec, factory(**{k: v for k, v in spec.params})))
    return tuple(resolved)


_SCAFFOLD_MAX_CHARS = 4000  # bound prompt bloat; an over-length scaffold fails open (skipped)


def resolve_scaffolds(cfg: HarnessConfig) -> tuple[ResolvedValidator, ...]:
    """Resolve method_scaffolds against SCAFFOLD_REGISTRY at solver construction (same fail-early
    contract as validators). A scaffold fn's signature is (template_id) -> str | None — it can
    never see instance data."""
    from lab.harness_mechanisms import SCAFFOLD_REGISTRY

    resolved = []
    for spec in cfg.method_scaffolds:
        if spec.name not in SCAFFOLD_REGISTRY:
            raise KeyError(
                f"harness config {cfg.config_id!r} references unregistered scaffold "
                f"{spec.name!r}; registered={sorted(SCAFFOLD_REGISTRY)}"
            )
        factory = SCAFFOLD_REGISTRY[spec.name]
        resolved.append((spec, factory(**{k: v for k, v in spec.params})))
    return tuple(resolved)


def render_scaffolds(
    scaffolds: tuple[ResolvedValidator, ...], template_id: str
) -> tuple[str, list[dict]]:
    """Concatenated scaffold text for this template (empty string = none) + fail-open mechanism
    error events (a raising or over-length scaffold is SKIPPED and evented, never fatal)."""
    parts: list[str] = []
    events: list[dict] = []
    for spec, fn in scaffolds:
        try:
            text = fn(template_id)
        except Exception as exc:  # noqa: BLE001 — fail-open containment is the contract
            events.append(_mechanism_error_event(spec, exc))
            continue
        if text is None:
            continue
        if not isinstance(text, str) or len(text) > _SCAFFOLD_MAX_CHARS:
            events.append(
                _mechanism_error_event(spec, ValueError("scaffold not a string or over-length"))
            )
            continue
        parts.append(text)
    return "\n\n".join(parts), events


def _mechanism_error_event(spec: MechanismSpec, exc: Exception) -> dict:
    return {
        "tool": MECHANISM_ERROR_TOOL,
        "arguments": {"mechanism": spec.name},
        "result": sanitize_error(exc),
    }


MISSING = object()
"""Sentinel for an ABSENT `refused` key. Callers pass args.get("refused", MISSING) so an
explicit JSON null is distinguishable from an omitted key (REV 5.3 review follow-up P3:
strict vocabulary means null is MALFORMED, only a genuinely absent key defers to the
answer fields)."""


def parse_refused(value) -> bool | None:
    """Strict interpretation of the model-supplied `refused` flag (REV 5.3 S1). NEVER truthiness:
    only JSON booleans and the explicit string vocabulary {"true","false"} (case-insensitive,
    stripped) parse; an ABSENT key (the MISSING sentinel) is 'not refused' (the answer fields
    decide); everything else — including explicit JSON null — is MALFORMED (None), a model
    format failure the caller must surface, never a silent coercion. bool("False") is True —
    that one expression suppressed 278 base-arm answers in r5gate0 before the external review
    caught it."""
    if value is MISSING:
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


def intercept_submit(
    validators: tuple[ResolvedValidator, ...],
    max_rejections: int,
    template_id: str,
    args: dict,
    observations: list,
    rejections_so_far: int,
    remaining_s: float | None = None,
    min_retry_headroom_s: float = 0.0,
) -> tuple[str | None, list[dict]]:
    """The pre-submit state machine (SYNCHRONOUS PURE decision — the closure appends to
    submit_box/rejected_submits before any await, so cancellation can never tear the state).

    Returns (feedback | None, mechanism_error_events). None = ACCEPT the submit; a string =
    REJECT, send the feedback, let the agent retry. Pinned state table (tests cover every cell):
      - rejection budget exhausted           -> ACCEPT unconditionally
      - remaining_s < min_retry_headroom_s   -> ACCEPT unconditionally (budget-aware, iteration
                                                2: a rejection with no time to act on it is a
                                                pure wall-clock loss; remaining_s=None — no
                                                clock — or headroom 0.0 disables the check)
      - refused=true payload                 -> ACCEPT silently (never evaluated)
      - validator returns None               -> that validator accepts (incl. cannot-reconcile:
                                                rejecting what it cannot check punishes paths it
                                                cannot help, and is itself a method hint)
      - validator returns feedback           -> REJECT iff the runtime guard passes; a guard
                                                violation FAILS OPEN as a mechanism error
      - validator raises                     -> FAIL OPEN (accept) + sanitized crash event; the
                                                row is later excluded as apparatus, never scored
                                                against the model
    Malformed / both-set payloads reach the validators like any dict; a well-written mechanism
    returns None for what it cannot evaluate (the frame does not rescue malformed submissions).
    """
    if not validators or rejections_so_far >= max_rejections:
        return None, []
    if remaining_s is not None and min_retry_headroom_s > 0.0:
        if remaining_s < min_retry_headroom_s:
            return None, []  # budget-aware: no time to act on a rejection -> accept, don't gamble
    # REV 5.3 S1: strict parse, never truthiness — the string "False" used to bypass every
    # validator here (verify-retry silently OFF for string-boolean submitters: arm-asymmetric).
    if isinstance(args, dict) and parse_refused(args.get("refused", MISSING)) is True:
        return None, []
    events: list[dict] = []
    for spec, fn in validators:
        try:
            feedback = fn(template_id, args, observations)
        except Exception as exc:  # noqa: BLE001 — fail-open containment is the contract
            events.append(_mechanism_error_event(spec, exc))
            continue
        if feedback is None:
            continue
        violation = feedback_violation(feedback)
        if violation is not None:
            events.append(_mechanism_error_event(spec, ValueError(violation)))
            continue
        return feedback, events
    return None, events


# --- named promoted configs (round 5, plan D15) ---------------------------------------------------
# THE round-3-promoted default harness (PR #56; loop journal scaffold-psgc-v1). ONE definition —
# gate_run / teacher_corpus_run / sft_corpus previously each constructed it inline, and the
# sft_corpus copy carried NO config_hash assertion (the one real drift hazard against the
# matched-pair student-context invariant). The import-time assertion is the loud tripwire: any
# semantic drift in the constituents moves config_hash and fails at import, everywhere at once.
SCAFFOLD_PSGC_V1_HASH = "1270f449285ba0034d8e9738618b48d5987d16588e04889f1c90f8ea68337d15"
SCAFFOLD_PSGC_V1 = HarnessConfig(
    config_id="scaffold-psgc-v1",
    pre_submit_validators=(MechanismSpec.make("pre_submit_grounding_check_freshpath"),),
    max_rejections=2,
    min_retry_headroom_s=150.0,
    method_scaffolds=(MechanismSpec.make("briefing_method_recipe"),),
)
assert config_hash(SCAFFOLD_PSGC_V1) == SCAFFOLD_PSGC_V1_HASH

# U7 Round-6 matched apparatus: identical pair-scoped verify/retry and budgets;
# the declared static scaffold is the sole mechanism difference.
ROUND6_PAIRWISE_RETRY = HarnessConfig(
    config_id="r6-pairwise-retry",
    pre_submit_validators=(MechanismSpec.make("pre_submit_grounding_check_freshpath"),),
    max_rejections=2,
    min_retry_headroom_s=150.0,
)
ROUND6_PAIRWISE_SCAFFOLD_RETRY = HarnessConfig(
    config_id="r6-pairwise-scaffold-retry",
    pre_submit_validators=(MechanismSpec.make("pre_submit_grounding_check_freshpath"),),
    max_rejections=2,
    min_retry_headroom_s=150.0,
    method_scaffolds=(MechanismSpec.make("pairwise2_method_recipe"),),
)
ROUND6_PAIRWISE_RETRY_HASH = "921c6af5cdf49e50903cc35757428f45220d607ee7757a57c5fa06deb905fa17"
ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH = (
    "ddf82e72a5b9221615c87f0688306a0c7e2c94d83efee951d9f68127755ccb97"
)
assert config_hash(ROUND6_PAIRWISE_RETRY) == ROUND6_PAIRWISE_RETRY_HASH
assert config_hash(ROUND6_PAIRWISE_SCAFFOLD_RETRY) == ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH
