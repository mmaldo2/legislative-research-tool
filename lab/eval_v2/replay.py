"""Offline Inspect rescoring and data-only historical U8B comparison."""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from inspect_ai import score_async
from inspect_ai.log import EvalLog, read_eval_log, write_eval_log
from inspect_ai.model import get_model

from lab.eval_v2.contracts import (
    AdmissionVerdict,
    AnswerVerdict,
    EvidenceState,
    QualificationVerdict,
    SampleEvaluation,
)
from lab.eval_v2.inspect_task import (
    MOCK_MODEL_NAME,
    scientific_components,
)
from lab.eval_v2.pairwise import (
    INVENTORY_PATH,
    REPO_ROOT,
    MemberEvidence,
    PairwiseAuditRow,
    PairwiseSubmission,
    SourceSnapshot,
    VoteRecord,
    evaluate_pairwise,
    load_pairwise_audit,
)


@dataclass(frozen=True, slots=True)
class HistoricalRowResult:
    position: int
    candidate_id: str
    raw_path: str
    answer_verdict: str
    evidence_qualification: str
    corpus_admission: str
    evidence_state: str
    legacy_collapsed_correct: bool
    alias_resolution_used: bool
    prospective_difference: str | None


@dataclass(frozen=True, slots=True)
class HistoricalComparison:
    rows: tuple[HistoricalRowResult, ...]

    @property
    def counts(self) -> dict[str, int]:
        return {
            "population": len(self.rows),
            "answer_pass": sum(
                row.answer_verdict == AnswerVerdict.PASS.value for row in self.rows
            ),
            "evidence_pass": sum(
                row.evidence_qualification == QualificationVerdict.PASS.value
                for row in self.rows
            ),
            "corpus_admit": sum(
                row.corpus_admission == AdmissionVerdict.ADMIT.value
                for row in self.rows
            ),
            "legacy_collapsed_correct": sum(
                row.legacy_collapsed_correct for row in self.rows
            ),
            "answer_vs_legacy_disagreements": sum(
                (
                    row.answer_verdict == AnswerVerdict.PASS.value
                    and not row.legacy_collapsed_correct
                )
                or (
                    row.answer_verdict != AnswerVerdict.PASS.value
                    and row.legacy_collapsed_correct
                )
                for row in self.rows
            ),
            "admission_vs_legacy_disagreements": sum(
                (
                    row.corpus_admission == AdmissionVerdict.ADMIT.value
                    and not row.legacy_collapsed_correct
                )
                or (
                    row.corpus_admission != AdmissionVerdict.ADMIT.value
                    and row.legacy_collapsed_correct
                )
                for row in self.rows
            ),
            "alias_resolution_used": sum(
                row.alias_resolution_used for row in self.rows
            ),
            "prospective_differences": sum(
                row.prospective_difference is not None for row in self.rows
            ),
        }


def _score_payload(log: EvalLog) -> dict[str, dict[str, Any]]:
    payload: dict[str, dict[str, Any]] = {}
    for sample in log.samples or ():
        if len(sample.scores) != 1:
            raise ValueError(f"sample {sample.id} must have exactly one scientific score")
        score = next(iter(sample.scores.values()))
        payload[str(sample.id)] = {
            "value": dict(score.value) if isinstance(score.value, dict) else score.value,
            "metadata": dict(score.metadata or {}),
        }
    return payload


async def rescore_inspect_log(source: Path, destination: Path) -> EvalLog:
    """Rescore a saved log without executing its original model, solver, or tools."""

    original = read_eval_log(str(source))
    working = copy.deepcopy(original)
    working.eval.model = MOCK_MODEL_NAME
    working.eval.model_roles = None
    rescored = await score_async(
        log=working,
        scorers=[scientific_components()],
        model=get_model(MOCK_MODEL_NAME, memoize=False),
        model_roles={},
        action="overwrite",
        display="none",
        copy=False,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_eval_log(rescored, str(destination))
    return rescored


def _inventory() -> dict[str, Any]:
    value = json.loads(INVENTORY_PATH.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("pairwise inventory must be an object")
    return value


def _historical_path(relative: str) -> Path:
    path = (REPO_ROOT / relative).resolve()
    if REPO_ROOT not in path.parents:
        raise ValueError("historical artifact path escapes repository")
    return path


def _raw_path(position: int) -> Path:
    inventory = _inventory()
    replacement = inventory["replacement_raw_by_position"].get(str(position))
    relative = (
        replacement
        if replacement is not None
        else str(inventory["primary_raw_pattern"]).format(position=position)
    )
    return _historical_path(relative)


def _legacy_correct_by_position() -> dict[int, tuple[str, bool]]:
    inventory = _inventory()
    manifest_path = _historical_path(str(inventory["primary_manifest_path"]))
    closure_path = _historical_path(str(inventory["recovery_closure_path"]))
    before = {
        path: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (manifest_path, closure_path)
    }
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    closure = json.loads(closure_path.read_text(encoding="utf-8"))
    values = {
        int(row["position"]): (str(row["candidate_id"]), bool(row["correct"]))
        for row in manifest["positions"]
        if 81 <= int(row["position"]) <= 127
    }
    replacement = closure["replacement_result"]
    values[80] = (
        str(replacement["candidate_id"]),
        bool(replacement["correct"]),
    )
    if set(values) != set(range(80, 128)):
        raise ValueError("legacy derived comparison does not cover positions 80 through 127")
    for path, digest in before.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"historical derived artifact changed during replay: {path}")
    return values


def _json_object(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, str):
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _decode_position_payload(payload: dict[str, Any]) -> tuple[VoteRecord, ...] | None:
    legend = payload.get("legend")
    rows = payload.get("rows")
    if not isinstance(legend, dict) or not isinstance(rows, list):
        return None
    prefix = legend.get("id_prefix")
    options = legend.get("options")
    if not isinstance(prefix, str) or not isinstance(options, list):
        return None
    records: list[VoteRecord] = []
    try:
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                return None
            suffix, option_index = row
            records.append(
                VoteRecord(
                    event_id=f"{prefix}{suffix}",
                    option=str(options[int(option_index)]).casefold(),
                )
            )
    except (IndexError, TypeError, ValueError):
        return None
    if payload.get("count") != len(records):
        return None
    return tuple(records)


def _historical_evidence(
    row: PairwiseAuditRow,
    raw: dict[str, Any],
    source: SourceSnapshot,
) -> tuple[tuple[MemberEvidence, ...], bool]:
    calls = {
        str(call["call_id"]): call
        for call in raw.get("tool_calls", ())
        if isinstance(call, dict) and call.get("call_id") is not None
    }
    resolved: set[str] = set()
    alias_used = False
    observations = raw.get("tool_observations", ())
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        call = calls.get(str(observation.get("call_id")))
        if call is None or call.get("name") != "find_people":
            continue
        payload = _json_object(observation.get("content"))
        if payload is None or not isinstance(payload.get("people"), list):
            continue
        query = str(call.get("arguments", {}).get("name", ""))
        for person in payload["people"]:
            if not isinstance(person, dict) or person.get("person_id") is None:
                continue
            person_id = str(person["person_id"])
            resolved.add(person_id)
            canonical = source.people.get(person_id)
            if canonical is not None and " ".join(query.casefold().split()) != " ".join(
                canonical.casefold().split()
            ):
                alias_used = True

    if row.candidate.is_refusal:
        for observation in observations:
            if not isinstance(observation, dict):
                continue
            call = calls.get(str(observation.get("call_id")))
            if (
                call is not None
                and call.get("name") == "get_member_vote_positions"
                and str(call.get("arguments", {}).get("person_id", ""))
                == row.candidate.person_a
                and "not found" in str(observation.get("content", "")).casefold()
                and row.candidate.person_a in row.candidate.fictional_components
            ):
                return (
                    (
                        MemberEvidence(
                            person_id=row.candidate.person_a,
                            queried_as=row.candidate.person_a,
                            state=EvidenceState.COMPLETE_EMPTY,
                            complete=True,
                            records=(),
                        ),
                    ),
                    alias_used,
                )
        return (), alias_used

    evidence: list[MemberEvidence] = []
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        call = calls.get(str(observation.get("call_id")))
        if call is None or call.get("name") != "get_member_vote_positions":
            continue
        payload = _json_object(observation.get("content"))
        if payload is None:
            continue
        records = _decode_position_payload(payload)
        person_id = str(payload.get("person_id", ""))
        if person_id not in {row.candidate.person_a, row.candidate.person_b}:
            continue
        complete = bool(
            records is not None
            and payload.get("congress") == "118"
            and str(payload.get("chamber", "")).casefold() == "house"
        )
        evidence.append(
            MemberEvidence(
                person_id=person_id,
                queried_as=str(call.get("arguments", {}).get("person_id", "")),
                state=(
                    EvidenceState.OBSERVED if complete else EvidenceState.TRUNCATED
                ),
                complete=complete,
                records=records or (),
            )
        )
    return tuple(evidence), alias_used


def _historical_submission(row: PairwiseAuditRow, answer: object) -> PairwiseSubmission:
    if row.candidate.is_refusal:
        return PairwiseSubmission(refused=answer == "not_in_the_data")
    if not isinstance(answer, dict):
        return PairwiseSubmission(refused=False)
    return PairwiseSubmission(
        refused=False,
        agreements=(
            int(answer["agreements"]) if isinstance(answer.get("agreements"), int) else None
        ),
        shared_events=(
            int(answer["shared_events"])
            if isinstance(answer.get("shared_events"), int)
            else None
        ),
    )


def compare_historical_pairwise() -> HistoricalComparison:
    """Decode and prospectively score all 48 effective historical pairwise rows."""

    audit = load_pairwise_audit()
    source = audit.source
    legacy = _legacy_correct_by_position()
    seen: set[str] = set()
    results: list[HistoricalRowResult] = []
    for row in audit.rows:
        path = _raw_path(row.candidate.position)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        raw = json.loads(path.read_text(encoding="utf-8"))
        candidate_id = str(raw.get("candidate_id"))
        if candidate_id != row.candidate.candidate_id:
            raise ValueError(f"historical candidate mismatch at position {row.candidate.position}")
        if candidate_id in seen:
            raise ValueError(f"duplicate historical candidate: {candidate_id}")
        seen.add(candidate_id)
        legacy_candidate_id, legacy_correct = legacy[row.candidate.position]
        if legacy_candidate_id != candidate_id:
            raise ValueError(
                f"legacy derived candidate mismatch at position {row.candidate.position}"
            )
        evidence, alias_used = _historical_evidence(row, raw, source)
        evaluation: SampleEvaluation = evaluate_pairwise(
            row.candidate,
            row.recomputed_gold,
            _historical_submission(row, raw.get("answer")),
            evidence,
        )
        after = hashlib.sha256(path.read_bytes()).hexdigest()
        if before != after:
            raise RuntimeError(f"historical raw artifact changed during replay: {path}")
        difference = None
        if (
            alias_used
            and evaluation.corpus_admission is AdmissionVerdict.ADMIT
            and not legacy_correct
        ):
            difference = "stable_identity_alias_accepted_prospectively"
        results.append(
            HistoricalRowResult(
                position=row.candidate.position,
                candidate_id=candidate_id,
                raw_path=str(path.relative_to(REPO_ROOT)).replace("\\", "/"),
                answer_verdict=evaluation.answer_verdict.value,
                evidence_qualification=evaluation.evidence_qualification.value,
                corpus_admission=evaluation.corpus_admission.value,
                evidence_state=evaluation.evidence_state.value,
                legacy_collapsed_correct=legacy_correct,
                alias_resolution_used=alias_used,
                prospective_difference=difference,
            )
        )
    return HistoricalComparison(rows=tuple(results))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    rescore = subparsers.add_parser("rescore")
    rescore.add_argument("source", type=Path)
    rescore.add_argument("destination", type=Path)
    subparsers.add_parser("historical")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    if args.command == "rescore":
        rescored = asyncio.run(rescore_inspect_log(args.source, args.destination))
        print(json.dumps(_score_payload(rescored), sort_keys=True))
    else:
        print(json.dumps(compare_historical_pairwise().counts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "HistoricalComparison",
    "HistoricalRowResult",
    "compare_historical_pairwise",
    "rescore_inspect_log",
]
