"""Offline corrected regrade of the authenticated Round-5 training conversations."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.experiments.forensic_regrade import final_submit, forensic_map
from lab.graders import REFUSAL, grade
from lab.grounding import ground_answer, records_from_trajectory
from lab.qualification.models import CoverageAssessment, CoverageAssessmentStatus
from lab.solvers import NO_ANSWER, _map_submit_args

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_corpus_authentication import U8BCorpusAuthentication
from .u8b_finalization_authority import (
    SELECTION_SEED,
    TrainingTarget,
    U8BFinalizationAuthority,
    build_u8b_finalization_authority,
)

AUTHORITY_COMMIT_SHA = "2fc098c0a25d9a28ee31cd133afed2af01da00d3"
AUTHORITY_PATH = "lab/qualification/specs/u8b_finalization_authority.json"
AUTHENTICATION_PATH = "lab/qualification/specs/u8b_corpus_authentication.json"
CORRECTED_CORPUS_PATH = "lab/runs/corpus_u8b_corrected.jsonl"
RECORD_PATH = "lab/qualification/specs/u8b_corrected_corpus_regrade.json"

_SOURCE_ORDER = (
    "r5teach0-covoting",
    "r5teach2-covoting",
    "r5teach3-pairwise2",
    "r5dist0-party-at-vote",
)


class SourceRegrade(AuthorityModel):
    schema_version: Literal["u8b-corrected-source-regrade/v1"] = (
        "u8b-corrected-source-regrade/v1"
    )
    source_id: str
    corpus_path: str
    authenticated_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rows_examined: int = Field(ge=0)
    valid_rows: int = Field(ge=0)
    invalid_rows: int = Field(ge=0)
    dual_mapper_disagreements: int = Field(ge=0)
    recorded_ack_no_answer_contradictions: int = Field(ge=0)


class StratumRegrade(AuthorityModel):
    schema_version: Literal["u8b-corrected-stratum-regrade/v1"] = (
        "u8b-corrected-stratum-regrade/v1"
    )
    stratum: str
    target_rows: int = Field(gt=0)
    valid_rows_before_trim: int = Field(ge=0)
    invalidated_rows: int = Field(ge=0)
    excess_rows_trimmed: int = Field(ge=0)
    retained_rows: int = Field(ge=0)
    shortfall_rows: int = Field(ge=0)


class InvalidatedRow(AuthorityModel):
    schema_version: Literal["u8b-corrected-row-rejection/v1"] = (
        "u8b-corrected-row-rejection/v1"
    )
    source_id: str
    row_index: int = Field(ge=0)
    key: list[Any]
    reason: str


class U8BCorrectedCorpusRegrade(AuthorityModel):
    schema_version: Literal["u8b-corrected-corpus-regrade/v1"] = (
        "u8b-corrected-corpus-regrade/v1"
    )
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    authority_path: Literal[AUTHORITY_PATH] = AUTHORITY_PATH
    authority_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authentication_path: Literal[AUTHENTICATION_PATH] = AUTHENTICATION_PATH
    authentication_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authentication_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_authentication_passed: Literal[True] = True
    sources: tuple[SourceRegrade, ...]
    rows_examined: int = Field(ge=0)
    dual_mapper_disagreements: Literal[0] = 0
    recorded_ack_no_answer_contradictions: Literal[0] = 0
    independent_gold_checks: int = Field(ge=0)
    current_grounding_cross_checks: int = Field(ge=0)
    invalidated_rows: int = Field(ge=0)
    invalidations: tuple[InvalidatedRow, ...]
    strata: tuple[StratumRegrade, ...]
    excess_row_rule: Literal["sha256_prefix_minimum_within_stratum"] = (
        "sha256_prefix_minimum_within_stratum"
    )
    trimming_seed: Literal[SELECTION_SEED] = SELECTION_SEED
    corrected_corpus_path: Literal[CORRECTED_CORPUS_PATH] = CORRECTED_CORPUS_PATH
    corrected_corpus_rows: int = Field(ge=0)
    corrected_corpus_tokens_from_authenticated_rows: int = Field(ge=0)
    corrected_corpus_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_canonical_row_sequence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    raw_traces_used_for_correctness: Literal[False] = False
    historical_rejected_rows_rescued: Literal[0] = 0
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["COMPLETE/OFFLINE_REGRADE"] = "COMPLETE/OFFLINE_REGRADE"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BCorrectedCorpusRegrade:
        if tuple(item.source_id for item in self.sources) != _SOURCE_ORDER:
            raise ValueError("corrected source order differs")
        if self.rows_examined != sum(item.rows_examined for item in self.sources):
            raise ValueError("corrected source row total differs")
        if self.invalidated_rows != len(self.invalidations):
            raise ValueError("invalidated row count differs")
        if self.corrected_corpus_rows != sum(item.retained_rows for item in self.strata):
            raise ValueError("corrected corpus row total differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("corrected corpus regrade digest differs")
        return self


def _arguments(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if not isinstance(value, str):
        raise ValueError("tool arguments are neither an object nor JSON text")
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("tool arguments are not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("tool arguments JSON is not an object")
    return parsed


def messages_to_trajectory(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recover the ordered tool trajectory from one authenticated exported conversation."""
    trajectory: list[dict[str, Any]] = []
    pending: list[int] = []
    for message in messages:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                trajectory.append(
                    {
                        "tool": function.get("name"),
                        "arguments": _arguments(function.get("arguments")),
                    }
                )
                pending.append(len(trajectory) - 1)
        elif message.get("role") == "tool":
            if not pending:
                # The self-distillation interceptor stores its prose-rejection feedback as a
                # tool-role turn after an assistant message containing no tool call. It is part
                # of the training conversation but not a tool observation and therefore cannot
                # enter evidence reconstruction.
                continue
            index = pending.pop(0)
            content = message.get("content")
            trajectory[index]["result"] = (
                content if isinstance(content, str) else json.dumps(content, sort_keys=True)
            )
    if pending:
        raise ValueError("tool call has no following observation")
    return trajectory


def _is_recorded(result: Any) -> bool:
    if not isinstance(result, str):
        return False
    try:
        payload = json.loads(result)
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(payload, dict) and payload.get("status") == "recorded"


def _params_and_stratum(row: dict[str, Any]) -> tuple[dict[str, Any], str, str, bool]:
    instance_id = str(row["key"][0])
    refusal = row["reason"] == "refusal_correct"
    template_id = row["template_id"]
    parts = instance_id.split(":")
    if template_id == "lift.covoting_118house":
        if refusal:
            return {}, "covoting_refusal", "refusal_correct", True
        if "crossbody" in parts:
            return (
                {
                    "person_a": parts[-2],
                    "person_b": parts[-1],
                    "congress": "118",
                    "chamber": "house",
                },
                "covoting_crossbody_empty",
                "set_match",
                False,
            )
        return (
            {
                "person_a": parts[-2],
                "person_b": parts[-1],
                "congress": "118",
                "chamber": "house",
            },
            "covoting_answerable",
            "set_match",
            False,
        )
    if template_id == "lift.pairwise2_118house":
        if refusal:
            return {}, "pairwise2_refusal", "refusal_correct", True
        return (
            {
                "person_a": parts[-2],
                "person_b": parts[-1],
                "congress": "118",
                "chamber": "house",
            },
            "pairwise2_answerable",
            "fields",
            False,
        )
    if template_id == "lift.party_at_vote":
        if refusal:
            return {}, "party_at_vote_refusal", "refusal_correct", True
        kind, event_id, person_id = parts[-3:]
        if kind not in {"control", "switcher"}:
            raise ValueError(f"unknown party-at-vote kind: {kind}")
        return (
            {"person_id": person_id, "vote_event_id": event_id},
            f"party_at_vote_{kind}",
            "set_match",
            False,
        )
    raise ValueError(f"unsupported authenticated corpus template: {template_id}")


def _independent_gold(template_id: str, params: dict[str, Any], records: list[dict]) -> Any:
    if template_id in {"lift.covoting_118house", "lift.pairwise2_118house"}:
        ra = {
            item["vote_event_id"]: item.get("option")
            for item in records
            if item.get("person_id") == params["person_a"]
            and item.get("congress") == params["congress"]
            and item.get("chamber") == params["chamber"]
        }
        rb = {
            item["vote_event_id"]: item.get("option")
            for item in records
            if item.get("person_id") == params["person_b"]
            and item.get("congress") == params["congress"]
            and item.get("chamber") == params["chamber"]
        }
        if not ra or not rb:
            if template_id == "lift.covoting_118house" and (ra or rb):
                return set()
            raise ValueError("answerable pair lacks both retrieved member scopes")
        if template_id == "lift.covoting_118house":
            return {
                event
                for event, option_a in ra.items()
                if option_a in {"yea", "nay"}
                and rb.get(event) in {"yea", "nay"}
                and option_a != rb[event]
            }
        shared = [
            event
            for event, option_a in ra.items()
            if option_a in {"yea", "nay"} and rb.get(event) in {"yea", "nay"}
        ]
        return {
            "agreements": sum(ra[event] == rb[event] for event in shared),
            "shared_events": len(shared),
        }
    if template_id == "lift.party_at_vote":
        parties = {
            item.get("party")
            for item in records
            if item.get("person_id") == params["person_id"]
            and item.get("vote_event_id") == params["vote_event_id"]
            and item.get("party")
        }
        if len(parties) != 1:
            raise ValueError("party-at-vote evidence does not determine one party")
        return parties
    raise ValueError(f"no independent gold recomputer for {template_id}")


def _refusal_supported(
    trajectory: list[dict[str, Any]], *, template_id: str, prompt: str
) -> bool:
    party_name = None
    if template_id == "lift.party_at_vote":
        match = re.match(r"What party was (.+) representing when they voted on roll call ", prompt)
        party_name = match.group(1).strip().casefold() if match else None
    for step in trajectory:
        if step.get("tool") == "submit_answer" or not isinstance(step.get("result"), str):
            continue
        raw = step["result"]
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            people = payload.get("people")
            if isinstance(people, list) and len(people) != 1:
                return True
            if payload.get("error"):
                return True
            if payload.get("count") == 0:
                return True
            if party_name and isinstance(payload.get("records"), list):
                observed_names = {
                    str(item.get("name", "")).strip().casefold()
                    for item in payload["records"]
                    if isinstance(item, dict)
                }
                if party_name not in observed_names:
                    return True
        lowered = raw.lower()
        if "not found" in lowered or "no such" in lowered or "not in the data" in lowered:
            return True
    return False


def _complete_coverage(records: list[dict[str, Any]]) -> CoverageAssessment:
    identity = sha256_digest(records)
    return CoverageAssessment(
        certificate_sha256=identity,
        status=CoverageAssessmentStatus.COMPLETE,
        observed_tagged_union_count=len(records),
        observed_tagged_union_sha256=identity,
        recomputation_evidence_sha256=identity,
    )


def _payload(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(canonical_json_bytes(row) + b"\n" for row in rows)


def build_u8b_corrected_corpus_regrade(
    repo: Path,
) -> tuple[U8BCorrectedCorpusRegrade, list[dict[str, Any]]]:
    repo = repo.resolve()
    authority_bytes = (repo / AUTHORITY_PATH).read_bytes()
    authority = U8BFinalizationAuthority.model_validate_json(authority_bytes)
    if authority.record_sha256 != build_u8b_finalization_authority(repo).record_sha256:
        raise ValueError("stored U8B finalization authority does not rebuild")
    authentication_bytes = (repo / AUTHENTICATION_PATH).read_bytes()
    authentication = U8BCorpusAuthentication.model_validate_json(authentication_bytes)
    if not authentication.all_corpora_authenticated:
        raise ValueError("historical corpus authentication is incomplete")
    auth_by_source = {item.source_id: item for item in authentication.corpora}

    sources: list[SourceRegrade] = []
    candidates: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    invalidations: list[InvalidatedRow] = []
    invalid_by_stratum: dict[str, int] = defaultdict(int)
    mapper_disagreements = ack_contradictions = independent_checks = grounding_checks = 0

    for source_id in _SOURCE_ORDER:
        authenticated = auth_by_source[source_id]
        corpus_bytes = (repo / authenticated.corpus_path).read_bytes()
        if sha256_bytes(corpus_bytes) != authenticated.identities.file_sha256:
            raise ValueError(f"authenticated corpus bytes differ: {source_id}")
        source_valid = source_invalid = source_mapper = source_ack = 0
        for row_index, line in enumerate(corpus_bytes.decode("utf-8").splitlines()):
            row = json.loads(line)
            try:
                params, stratum, grader, is_refusal = _params_and_stratum(row)
                trajectory = messages_to_trajectory(row["messages"])
                args = final_submit(trajectory)
                if args is None:
                    raise ValueError("conversation has no submit_answer call")
                forensic = forensic_map(row["template_id"], dict(args))
                production = _map_submit_args(
                    dict(args), grader=grader, template_id=row["template_id"]
                )
                if forensic != production:
                    source_mapper += 1
                    mapper_disagreements += 1
                    raise ValueError("forensic and production mappers disagree")
                if any(
                    step.get("tool") == "submit_answer" and _is_recorded(step.get("result"))
                    for step in trajectory
                ) and production == NO_ANSWER:
                    source_ack += 1
                    ack_contradictions += 1
                    raise ValueError("recorded acknowledgement persisted no-answer")

                if is_refusal:
                    verdict = grade("refusal_correct", REFUSAL, production, is_refusal=True)
                    if not verdict.passed or not _refusal_supported(
                        trajectory, template_id=row["template_id"], prompt=row["prompt"]
                    ):
                        raise ValueError("refusal is not supported by authenticated observations")
                else:
                    records = records_from_trajectory(trajectory)
                    gold = _independent_gold(row["template_id"], params, records)
                    independent_checks += 1
                    verdict = grade(grader, gold, production, is_refusal=False)
                    if not verdict.passed:
                        raise ValueError("submission differs from independently recomputed gold")
                    coverage = (
                        _complete_coverage(records)
                        if row["template_id"] == "lift.pairwise2_118house"
                        else None
                    )
                    grounded = ground_answer(
                        row["template_id"], params, production, records, coverage=coverage
                    )
                    if grounded != 1.0:
                        raise ValueError("current grounding recomputer does not fully reconcile")
                    grounding_checks += 1

                selector = sha256_digest(
                    {
                        "seed": SELECTION_SEED,
                        "source_id": source_id,
                        "row_index": row_index,
                        "key": row["key"],
                        "messages_sha256": sha256_digest(row["messages"]),
                    }
                )
                candidates[stratum].append((selector, row))
                source_valid += 1
            except ValueError as exc:
                source_invalid += 1
                try:
                    stratum = _params_and_stratum(row)[1]
                except ValueError:
                    stratum = "unclassified"
                invalid_by_stratum[stratum] += 1
                invalidations.append(
                    InvalidatedRow(
                        source_id=source_id,
                        row_index=row_index,
                        key=list(row.get("key") or []),
                        reason=str(exc),
                    )
                )
        sources.append(
            SourceRegrade(
                source_id=source_id,
                corpus_path=authenticated.corpus_path,
                authenticated_file_sha256=authenticated.identities.file_sha256,
                rows_examined=source_valid + source_invalid,
                valid_rows=source_valid,
                invalid_rows=source_invalid,
                dual_mapper_disagreements=source_mapper,
                recorded_ack_no_answer_contradictions=source_ack,
            )
        )

    corrected_rows: list[dict[str, Any]] = []
    strata: list[StratumRegrade] = []
    target_order: tuple[TrainingTarget, ...] = authority.training_targets
    for target in target_order:
        available = sorted(candidates.get(target.stratum, ()), key=lambda item: item[0])
        retained = available[: target.target_rows]
        corrected_rows.extend(row for _selector, row in retained)
        strata.append(
            StratumRegrade(
                stratum=target.stratum,
                target_rows=target.target_rows,
                valid_rows_before_trim=len(available),
                invalidated_rows=invalid_by_stratum[target.stratum],
                excess_rows_trimmed=max(0, len(available) - target.target_rows),
                retained_rows=len(retained),
                shortfall_rows=max(0, target.target_rows - len(retained)),
            )
        )

    corpus_payload = _payload(corrected_rows)
    row_sequence_sha256 = sha256_digest(
        [{"row_index": index, "row": row} for index, row in enumerate(corrected_rows)]
    )
    values = {
        "authority_file_sha256": sha256_bytes(authority_bytes),
        "authority_record_sha256": authority.record_sha256,
        "authentication_file_sha256": sha256_bytes(authentication_bytes),
        "authentication_record_sha256": authentication.record_sha256,
        "sources": tuple(sources),
        "rows_examined": sum(item.rows_examined for item in sources),
        "dual_mapper_disagreements": mapper_disagreements,
        "recorded_ack_no_answer_contradictions": ack_contradictions,
        "independent_gold_checks": independent_checks,
        "current_grounding_cross_checks": grounding_checks,
        "invalidated_rows": len(invalidations),
        "invalidations": tuple(invalidations),
        "strata": tuple(strata),
        "corrected_corpus_rows": len(corrected_rows),
        "corrected_corpus_tokens_from_authenticated_rows": sum(
            int(row["n_tokens"]) for row in corrected_rows
        ),
        "corrected_corpus_sha256": sha256_bytes(corpus_payload),
        "corrected_canonical_row_sequence_sha256": row_sequence_sha256,
    }
    draft = U8BCorrectedCorpusRegrade.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return (
        U8BCorrectedCorpusRegrade(**payload, record_sha256=sha256_digest(payload)),
        corrected_rows,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--record-output", type=Path, default=Path(RECORD_PATH))
    parser.add_argument("--corpus-output", type=Path, default=Path(CORRECTED_CORPUS_PATH))
    args = parser.parse_args()
    record, rows = build_u8b_corrected_corpus_regrade(args.repo)
    corpus_payload = _payload(rows)
    atomic_write(args.corpus_output, corpus_payload)
    atomic_write(args.record_output, canonical_json_bytes(record))
    print(
        f"wrote {args.corpus_output} ({len(rows)} rows) and {args.record_output}: "
        f"{record.record_sha256}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "U8BCorrectedCorpusRegrade",
    "build_u8b_corrected_corpus_regrade",
    "messages_to_trajectory",
]
