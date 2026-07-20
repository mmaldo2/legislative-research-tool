"""FROZEN trace plumbing: the v1 TraceRecord, the single write_trace chokepoint, and the
once-per-run audit stamps (split content/contract hashes + dataset fingerprint).

JSONL is the source of truth (append-only, git-diffable, ships straight to a training
pipeline); DuckDB is the OLAP read-side on demand:
    duckdb.sql("SELECT * FROM read_json_auto('lab/runs/*.jsonl')")
NB: `gold`/`answer` are heterogeneous across templates (scalar option, dict, set->sorted-list),
so for a MIXED run dir pin those payload columns as JSON to keep auto-inference from choking,
e.g. read_json('lab/runs/*.jsonl', columns={'gold':'JSON','answer':'JSON', ...}). The analytic
surface (verdict.score, subscores, template_id, solver_kind) is monotyped regardless.

The record shape is forward-compatible for the live agent (policy/trajectory/raw + token/
cost sentinels) so perishable rollouts never need a schema migration to be captured.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lab.qualification.models import CoverageAssessment, EpisodeOutcome
from lab.scoring import Verdict
from src.ingestion.vote_parsers import (
    CHAMBER_HOUSE,
    CHAMBER_SENATE,
    OPTION_BUCKETS,
    VOTE_OPTION_MAP,
)

_LAB_DIR = Path(__file__).resolve().parent

# Files whose change is a GRADING-CONTRACT red flag (anti-cheat) vs files that grow with content.
# v2 (REV 4.7, commit ae445115): grounding.py joins the contract — reconciliation IS a grading
# rule, so its bytes live under grading_contract_hash from the moment the subscore activates.
_CONTRACT_FILES = ("scoring.py", "graders.py", "grounding.py")
_CONTENT_FILES = ("templates.py", "generate.py", "precompute.py")


def normalized_file_bytes(path: Path) -> bytes:
    """CONTENT-normalized bytes for hashing: CRLF folds to LF. Round-3 apparatus fix — on Windows
    with core.autocrlf=true, a branch checkout re-smudges line endings and silently moves a
    raw-byte hash with ZERO content change (observed 2026-07-03: the post-PR#55 checkout moved
    the raw contract hash off the d5f081af... value the r2rbrief manifest stamped AS-RUN).
    Normalizing makes hash = f(content), not f(line-ending accident): the normalized hash of the
    unchanged contract files EQUALS the stamped as-run value (golden-tested), so continuity with
    every v2 trace/manifest is restored, not rewritten."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def grading_contract_hash() -> str:
    """sha256 over the grading rules + the resolved vocab VALUES. A change here means someone
    touched how answers are scored — a review red flag, not legitimate content growth."""
    h = hashlib.sha256()
    for name in _CONTRACT_FILES:
        h.update(normalized_file_bytes(_LAB_DIR / name))
    vocab = {
        "OPTION_BUCKETS": list(OPTION_BUCKETS),
        "VOTE_OPTION_MAP": VOTE_OPTION_MAP,
        "CHAMBER_HOUSE": CHAMBER_HOUSE,
        "CHAMBER_SENATE": CHAMBER_SENATE,
    }
    h.update(json.dumps(vocab, sort_keys=True).encode())
    return h.hexdigest()


def content_hash() -> str:
    """sha256 over the gold-producing content (templates/sampler/precompute). Grows
    legitimately each phase as templates are added."""
    h = hashlib.sha256()
    for name in _CONTENT_FILES:
        h.update(normalized_file_bytes(_LAB_DIR / name))
    return h.hexdigest()


def dataset_fingerprint(conn, pre) -> dict:
    """Per-run DRIFT-DETECTION stamp (NOT reproduction — gold is computed against a mutating
    live DB). Engine-portable SQL. NB: vote_events/vote_records have no updated_at, so in-place
    count/option edits are invisible here. The vote_records count is reused from the precompute
    aggregate (`pre.total_vote_records`) to avoid a second full scan of the 5.4M-row table."""
    cur = conn.cursor()

    def scalar(sql: str) -> Any:
        cur.execute(sql)
        return cur.fetchone()[0]

    return {
        "vote_events": scalar("SELECT COUNT(*) FROM vote_events"),
        "vote_records": pre.total_vote_records,
        "people": scalar("SELECT COUNT(*) FROM people"),
        "sessions": scalar("SELECT COUNT(*) FROM sessions"),
        "bills": scalar("SELECT COUNT(*) FROM bills"),
        "completed_congresses": len(pre.completed_congresses),
        "max_vote_date": str(scalar("SELECT MAX(vote_date) FROM vote_events")),
        "max_people_updated_at": str(scalar("SELECT MAX(updated_at) FROM people")),
    }


@dataclass(frozen=True)
class RunContext:
    grading_contract_hash: str
    content_hash: str
    dataset_fingerprint: dict


class VerdictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    score: float
    feedback: str
    subscores: dict[str, float | None]


class TraceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)

    # v2 (REV 4.7): subscores.grounded may be non-None on agent rows; score/passed formula
    # unchanged (grounded is diagnostic, excluded from the mean by _SCORED_SUBSCORES).
    trace_schema_version: str = "v2"
    instance_id: str
    template_id: str
    tier: str
    params: dict
    prompt: str
    gold: Any
    grader: str
    is_refusal: bool
    refusal_reason: str | None = None
    policy: dict  # what GEPA optimizes; {"name": ...} for deterministic solvers
    solver_kind: Literal["deterministic", "agent"]
    answer: Any
    trajectory: list[dict] = Field(default_factory=list)
    raw: str  # non-destructive full final text (str(answer) for deterministic solvers)
    verdict: VerdictModel | None
    seed: int
    engine: str = "postgres"
    grading_contract_hash: str
    content_hash: str
    dataset_fingerprint: dict
    # forward-compat sentinels the live-agent slice fills:
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost: float | None = None  # cost is NOT a subscore — a top-level field only
    # SDK stop reason ("success" | budget/turn truncation | error). Lets the lift analysis EXCLUDE
    # non-success rollouts post-hoc from the jsonl (a truncation is a protocol miss, not a wrong
    # answer). Agent-sdk only; None for messages-api / deterministic solvers.
    result_subtype: str | None = None
    # U2 admission provenance. Historical rows remain readable with neutral defaults, but
    # production exporters reject neutral or qualification-only values.
    execution_mode: Literal["qualification_only", "production"] | None = None
    admission_digest: str | None = None
    message_stream_sha256: str | None = None
    # U5 qualification authority. Historical v2 rows remain readable with both absent, but
    # cannot acquire qualification through that compatibility path.
    outcome: EpisodeOutcome | None = None
    coverage_assessment: CoverageAssessment | None = None
    coverage_candidate_id: str | None = None
    coverage_manifest_sha256: str | None = None

    @model_validator(mode="after")
    def _u5_authority_is_consistent(self) -> "TraceRecord":
        from lab.qualification.models import CoverageAssessmentStatus, OutcomeKind

        if self.trace_schema_version == "u5" and self.outcome is None:
            raise ValueError("u5 trace requires a typed terminal outcome")
        if self.trace_schema_version != "u5" and (
            self.outcome is not None
            or self.coverage_assessment is not None
            or self.coverage_candidate_id is not None
            or self.coverage_manifest_sha256 is not None
        ):
            raise ValueError("legacy trace cannot acquire U5 authority fields")
        for label, value in (
            ("coverage_candidate_id", self.coverage_candidate_id),
            ("coverage_manifest_sha256", self.coverage_manifest_sha256),
        ):
            if value is not None and (
                len(value) != 64 or any(char not in "0123456789abcdef" for char in value)
            ):
                raise ValueError(f"{label} must be a full lowercase SHA-256")
        if self.outcome is not None and self.outcome.result_subtype != self.result_subtype:
            raise ValueError("typed outcome and legacy result_subtype disagree")
        if (
            self.trace_schema_version == "u5"
            and self.template_id == "lift.pairwise2_118house"
            and self.solver_kind == "agent"
            and not self.is_refusal
            and self.coverage_assessment is None
            and (
                self.outcome is None or self.outcome.kind != OutcomeKind.EVALUATOR_VALIDATOR_FAILURE
            )
        ):
            raise ValueError("u5 pairwise2 answerable trace requires a coverage assessment")
        if (
            self.coverage_assessment is not None
            and self.coverage_assessment.status != CoverageAssessmentStatus.COMPLETE
        ):
            if self.outcome is None or self.outcome.kind not in {
                OutcomeKind.TOOL_FAILURE,
                OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
                OutcomeKind.APPARATUS_FAILURE,
                OutcomeKind.MODEL_MALFORMATION,
                OutcomeKind.CONTROLLED_EXHAUSTION,
            }:
                raise ValueError("failed coverage must own a non-model terminal outcome")
        if (
            self.coverage_assessment is not None
            and self.coverage_assessment.status == CoverageAssessmentStatus.COMPLETE
            and (self.coverage_candidate_id is None or self.coverage_manifest_sha256 is None)
        ):
            raise ValueError("complete coverage requires adopted candidate and manifest identities")
        if self.verdict is None and (
            self.outcome is None
            or self.outcome.kind
            not in {OutcomeKind.EVALUATOR_VALIDATOR_FAILURE, OutcomeKind.APPARATUS_FAILURE}
        ):
            raise ValueError("a missing verdict requires a typed evaluator/apparatus incident")
        return self


def message_stream_sha256(stream: list[dict]) -> str:
    payload = json.dumps(stream, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return hashlib.sha256(payload).hexdigest()


class MessageStreamNormalizationError(ValueError):
    """Provider-native message content cannot be losslessly mapped to the canonical stream."""


def normalize_tool_result_content(content: Any) -> str:
    """Normalize the documented Claude SDK tool-result union without dropping unknown blocks."""

    if isinstance(content, str):
        return content
    if content is None:
        return ""
    if not isinstance(content, list):
        raise MessageStreamNormalizationError(
            f"tool result content has unsupported type {type(content).__name__}"
        )
    texts: list[str] = []
    for index, block in enumerate(content):
        if (
            not isinstance(block, dict)
            or set(block) != {"type", "text"}
            or block.get("type") != "text"
            or not isinstance(block.get("text"), str)
        ):
            raise MessageStreamNormalizationError(
                f"tool result content block {index} is not an exact text block"
            )
        texts.append(block["text"])
    return "\n".join(texts)


def _jsonable(value: Any) -> Any:
    """Coerce set-valued gold/answer to a SORTED list so the JSONL is byte-stable across seeded
    re-runs (a Python set serializes with nondeterministic element order). Dicts/scalars pass
    through unchanged (Pydantic preserves dict insertion order)."""
    if isinstance(value, set | frozenset):
        return sorted(value)
    return value


def build_record(
    inst,
    solver,
    answer: Any,
    verdict: Verdict,
    ctx: RunContext,
    seed: int,
    extras: dict | None = None,
) -> TraceRecord:
    """Project an Instance + solver + Verdict into the validated trace record (Pydantic
    validates on construction).

    `extras` is the ADDITIVE agent-telemetry channel (a live solver publishes it via
    `solver.trace_extras`): `trajectory` (tool calls), `raw` (final prose), `latency_ms`, and the
    token/cost sentinels. Deterministic solvers pass `extras=None` and keep the original defaults
    (`trajectory=[]`, `raw=str(answer)`, all sentinels None) — so their records are unchanged."""
    answer = _jsonable(answer)
    extras = dict(extras or {})
    admission = getattr(solver, "_admission_decision", None)
    if admission is not None:
        extras.setdefault("execution_mode", admission.request.execution_mode.value)
        extras.setdefault("admission_digest", admission.authorization_digest)
    return TraceRecord(
        trace_schema_version="u5" if extras.get("outcome") is not None else "v2",
        instance_id=inst.instance_id,
        template_id=inst.template_id,
        tier=inst.tier,
        params=inst.params,
        prompt=inst.prompt,
        gold=_jsonable(inst.gold),
        grader=inst.grader,
        is_refusal=inst.is_refusal,
        refusal_reason=inst.refusal_reason,
        policy=solver.policy,
        solver_kind=solver.kind,
        answer=answer,
        trajectory=extras.get("trajectory", []),
        raw=extras.get("raw", str(answer)),
        verdict=VerdictModel(
            passed=verdict.passed,
            score=verdict.score,
            feedback=verdict.feedback,
            subscores=dict(verdict.subscores),
        ),
        seed=seed,
        grading_contract_hash=ctx.grading_contract_hash,
        content_hash=ctx.content_hash,
        dataset_fingerprint=ctx.dataset_fingerprint,
        latency_ms=extras.get("latency_ms"),
        input_tokens=extras.get("input_tokens"),
        output_tokens=extras.get("output_tokens"),
        cost=extras.get("cost"),
        result_subtype=extras.get("result_subtype"),
        execution_mode=extras.get("execution_mode"),
        admission_digest=extras.get("admission_digest"),
        message_stream_sha256=(
            message_stream_sha256(extras["message_stream"])
            if isinstance(extras.get("message_stream"), list)
            else None
        ),
        outcome=extras.get("outcome"),
        coverage_assessment=extras.get("coverage_assessment"),
        coverage_candidate_id=extras.get("coverage_candidate_id"),
        coverage_manifest_sha256=extras.get("coverage_manifest_sha256"),
    )


def build_failure_record(
    inst,
    solver,
    answer: Any,
    outcome: EpisodeOutcome,
    ctx: RunContext,
    seed: int,
    extras: dict | None = None,
) -> TraceRecord:
    """Persist a typed evaluator/apparatus incident without fabricating a verdict."""
    extras = dict(extras or {})
    extras["outcome"] = outcome
    admission = getattr(solver, "_admission_decision", None)
    return TraceRecord(
        trace_schema_version="u5",
        instance_id=inst.instance_id,
        template_id=inst.template_id,
        tier=inst.tier,
        params=inst.params,
        prompt=inst.prompt,
        gold=_jsonable(inst.gold),
        grader=inst.grader,
        is_refusal=inst.is_refusal,
        refusal_reason=inst.refusal_reason,
        policy=solver.policy,
        solver_kind=solver.kind,
        answer=_jsonable(answer),
        trajectory=extras.get("trajectory", []),
        raw=extras.get("raw", str(answer)),
        verdict=None,
        seed=seed,
        grading_contract_hash=ctx.grading_contract_hash,
        content_hash=ctx.content_hash,
        dataset_fingerprint=ctx.dataset_fingerprint,
        latency_ms=extras.get("latency_ms"),
        input_tokens=extras.get("input_tokens"),
        output_tokens=extras.get("output_tokens"),
        cost=extras.get("cost"),
        result_subtype=extras.get("result_subtype"),
        execution_mode=extras.get(
            "execution_mode",
            admission.request.execution_mode.value if admission is not None else None,
        ),
        admission_digest=extras.get(
            "admission_digest",
            admission.authorization_digest if admission is not None else None,
        ),
        message_stream_sha256=(
            message_stream_sha256(extras["message_stream"])
            if isinstance(extras.get("message_stream"), list)
            else None
        ),
        outcome=outcome,
        coverage_assessment=extras.get("coverage_assessment"),
        coverage_candidate_id=extras.get("coverage_candidate_id"),
        coverage_manifest_sha256=extras.get("coverage_manifest_sha256"),
    )


def write_trace(record: TraceRecord, fh) -> None:
    """The ONLY writer. The record was already validated at construction (build_record);
    here we serialize exactly one JSON line and append."""
    from lab.qualification.canonical import canonical_json_bytes

    fh.write(canonical_json_bytes(record).decode("utf-8") + "\n")
