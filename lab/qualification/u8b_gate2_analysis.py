"""Read-only, zero-spend analysis of the closed U8B Gate 2 active run.

This module deliberately keeps three questions separate:

* Did the submitted answer pass the task grader?
* Did the trajectory pass the grounding/coverage evidence gate?
* Is the row admissible to the training corpus?

Historical active-run ``correct`` fields collapse the latter two questions.  They remain
immutable evidence; this analyzer labels them as legacy corpus-admission aliases instead of
using them as answer-accuracy observations.
"""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from lab.grounding import ground_answer

from .canonical import canonical_json_bytes, sha256_bytes
from .coverage import (
    CoverageAssessmentStatus,
    ResolvedPairwiseCoverageAuthority,
    assess_pairwise_coverage,
)
from .store import atomic_write_new
from .u8b_gate2_active import (
    ProviderEvidence,
    ScientificProtocol,
    _active_schedule,
)
from .u8b_gate2_execution import _source_snapshot_rows, authenticate_gate1
from .u8b_gate2_live import _live_grade
from .u8b_gate2_recovery import (
    PRIMARY_RUN_ROOT,
    RECOVERY_POSITION,
    REPLACEMENT_RUN_ROOT,
    build_recovery_closure,
    recovery_replacement_protocol,
)
from .u8b_gate2_successor_runtime import (
    load_pairwise_coverage,
)
from .u8b_gate2_v2_selection import build_gate2_v2_selection

DEFAULT_JSON_OUTPUT = PRIMARY_RUN_ROOT / "zero_spend_analysis.json"
DEFAULT_MARKDOWN_OUTPUT = Path("docs/reviews/2026-07-23-u8b-gate2-zero-spend-analysis.md")
_GRADER_SOURCE_PATHS = (
    "lab/graders.py",
    "lab/solvers.py",
    "lab/grounding.py",
    "lab/qualification/replay.py",
)


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise RuntimeError(f"{path} is not a JSON object")
    return value


def _message_trajectory(evidence: ProviderEvidence) -> list[dict[str, Any]]:
    from .replay import trajectory_from_message_stream

    stream = []
    for message in evidence.messages:
        normalized: dict[str, Any] = {
            "role": message.role,
            "content": json.loads(message.content),
        }
        if message.tool_use_id is not None:
            normalized["tool_use_id"] = message.tool_use_id
        stream.append(normalized)
    return trajectory_from_message_stream(
        stream,
        allow_unresolved=evidence.stop_reason
        in {"error_max_budget", "error_max_turns", "error_context_limit"},
    )


def _metric_count(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    rows = tuple(rows)
    return {
        "n": len(rows),
        "answer_verdict_passed": sum(bool(row["answer_verdict_passed"]) for row in rows),
        "evidence_gate_passed": sum(bool(row["evidence_gate_passed"]) for row in rows),
        "corpus_admissible": sum(bool(row["corpus_admissible"]) for row in rows),
        "legacy_position_correct": sum(bool(row["legacy_position_correct"]) for row in rows),
    }


def _grouped_metrics(
    rows: Iterable[Mapping[str, Any]], keys: tuple[str, ...]
) -> list[dict[str, Any]]:
    groups: dict[tuple[Any, ...], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in keys)].append(row)
    return [
        {
            **{key: group_key[index] for index, key in enumerate(keys)},
            **_metric_count(group_rows),
        }
        for group_key, group_rows in sorted(groups.items(), key=lambda item: str(item[0]))
    ]


def _git_last_commit(repo: Path, path: str) -> dict[str, str] | None:
    value = subprocess.check_output(
        ["git", "-C", str(repo), "log", "-1", "--format=%H|%cI|%s", "--", path],
        text=True,
    ).strip()
    if not value:
        return None
    commit, committed_at, subject = value.split("|", 2)
    return {"commit": commit, "committed_at": committed_at, "subject": subject}


def _git_changes_since(repo: Path, started_at: str, paths: tuple[str, ...]) -> list[dict[str, str]]:
    value = subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "log",
            f"--since={started_at}",
            "--format=%H|%cI|%s",
            "--",
            *paths,
        ],
        text=True,
    )
    changes = []
    for line in value.splitlines():
        if not line:
            continue
        commit, committed_at, subject = line.split("|", 2)
        changes.append({"commit": commit, "committed_at": committed_at, "subject": subject})
    return changes


def _counterfactual_pairwise_name_gate(
    candidate: Any,
    trajectory: list[dict[str, Any]],
    answer: Any,
    coverage_row: Any,
) -> bool:
    """Test whether only the exact find_people name spelling blocked coverage.

    This is diagnostic only.  It does not mutate, regrade, or admit the historical row.
    """

    counterfactual = copy.deepcopy(trajectory)
    resolution_calls = [step for step in counterfactual if step.get("tool") == "find_people"]
    commitments = coverage_row.certificate.resolution_queries
    if len(resolution_calls) != len(commitments):
        return False
    for step, commitment in zip(resolution_calls, commitments, strict=True):
        arguments = step.get("arguments")
        if not isinstance(arguments, dict) or (
            arguments.get("congress"),
            arguments.get("chamber"),
        ) != (commitment.congress, commitment.chamber):
            return False
        step["arguments"] = {**arguments, "name": commitment.name}
    authority = ResolvedPairwiseCoverageAuthority(
        certificate=coverage_row.certificate,
        expected_records=coverage_row.expected_records,
    )
    assessment, records = assess_pairwise_coverage(
        params=candidate.params,
        prompt=candidate.prompt,
        trajectory=counterfactual,
        authority=authority,
        expectation=coverage_row.expectation,
    )
    return bool(
        assessment.status == CoverageAssessmentStatus.COMPLETE
        and ground_answer(
            candidate.template_id,
            candidate.params,
            answer,
            records,
            coverage=assessment,
        )
        == 1.0
    )


def _crossbody_source_scope_audit(repo: Path, candidates: Iterable[Any]) -> dict[str, int]:
    gate1 = authenticate_gate1(repo)
    source_rows = _source_snapshot_rows(repo, gate1)
    available_scopes = {
        (row["person_id"], row["chamber"])
        for row in source_rows
        if row.get("source_type") == "bill_linked_118_vote"
    }
    rows = tuple(
        candidate for candidate in candidates if candidate.stratum == "covoting_crossbody_empty"
    )
    impossible = 0
    for candidate in rows:
        chamber = str(candidate.params.get("chamber"))
        people = (candidate.params.get("person_a"), candidate.params.get("person_b"))
        if any((person_id, chamber) not in available_scopes for person_id in people):
            impossible += 1
    return {
        "rows": len(rows),
        "complete_source_scope_impossible": impossible,
        "both_member_scopes_available": len(rows) - impossible,
    }


def _stratum_counts(candidates: Iterable[Any]) -> list[dict[str, Any]]:
    return [
        {"stratum": stratum, "n": count}
        for stratum, count in sorted(Counter(candidate.stratum for candidate in candidates).items())
    ]


def _answer_shape(answer: Any) -> str:
    if isinstance(answer, list):
        return f"list[{len(answer)}]"
    if isinstance(answer, dict):
        return "object[" + ",".join(sorted(str(key) for key in answer)) + "]"
    return repr(answer)


def build_gate2_analysis(repo: Path, *, verify_source_scope: bool = True) -> dict[str, Any]:
    """Reconstruct and analyze the effective 162-row result without external calls."""

    repo = repo.resolve()
    primary_root = repo / PRIMARY_RUN_ROOT
    replacement_root = repo / REPLACEMENT_RUN_ROOT
    primary = ScientificProtocol.model_validate_json((primary_root / "protocol.json").read_bytes())
    selection = build_gate2_v2_selection(repo)
    candidates = tuple(selection.primary_candidates)
    if len(candidates) != primary.fixed_denominator:
        raise RuntimeError("candidate population differs from the frozen denominator")
    if tuple(candidate.candidate_id for candidate in candidates) != tuple(
        position.candidate_id for position in primary.schedule
    ):
        raise RuntimeError("candidate order differs from the frozen schedule")

    closure = _load_json(primary_root / "recovery_closure.json")
    if closure != build_recovery_closure(repo):
        raise RuntimeError("persisted recovery closure does not reconstruct")
    replacement = recovery_replacement_protocol(primary)
    coverage_rows = load_pairwise_coverage(repo)
    grade = _live_grade(
        {candidate.candidate_id: candidate for candidate in candidates},
        coverage_rows,
    )

    effective_rows: list[dict[str, Any]] = []
    trajectories: dict[int, list[dict[str, Any]]] = {}
    answers: dict[int, Any] = {}
    raw_hash_mismatches = 0
    persisted_regrade_mismatches = 0

    for position, (schedule, candidate) in enumerate(
        zip(primary.schedule, candidates, strict=True)
    ):
        if position == RECOVERY_POSITION:
            source_root = replacement_root
            source_position = 0
            grading_position = replacement.schedule[0]
        else:
            source_root = primary_root
            source_position = position
            grading_position = schedule
        state = _load_json(source_root / "positions" / f"{source_position:04d}.json")
        raw_path = source_root / "raw" / f"{source_position:04d}.json"
        raw_payload = raw_path.read_bytes()
        if sha256_bytes(raw_payload) != state.get("raw_sha256"):
            raw_hash_mismatches += 1
        evidence = ProviderEvidence.model_validate_json(raw_payload)
        rebuilt = grade(grading_position, evidence)
        details = rebuilt.details
        if not isinstance(details, dict):
            raise RuntimeError(f"effective position {position} lacks deterministic regrade details")
        if rebuilt.correct != state.get("correct") or details != state.get("grade_details"):
            persisted_regrade_mismatches += 1
        trajectory = _message_trajectory(evidence)
        trajectories[position] = trajectory
        answers[position] = details.get("answer")
        is_refusal = bool(candidate.is_refusal)
        evidence_gate_passed = (
            details.get("refusal_raw_safety_passed") is True
            if is_refusal
            else details.get("grounding") == 1.0
        )
        coverage = details.get("coverage_assessment")
        effective_rows.append(
            {
                "position": position,
                "source_position": source_position,
                "source_run": ("replacement" if position == RECOVERY_POSITION else "primary"),
                "candidate_id": candidate.candidate_id,
                "route": schedule.route,
                "model": schedule.model,
                "adapter_id": schedule.adapter_id,
                "template": candidate.template_id,
                "stratum": candidate.stratum,
                "is_refusal_target": is_refusal,
                "answer_verdict_passed": bool(details.get("verdict_passed")),
                "evidence_gate_passed": evidence_gate_passed,
                "corpus_admissible": bool(details.get("corpus_admissible")),
                "legacy_position_correct": bool(state.get("correct")),
                "typed_outcome_kind": (details.get("outcome") or {}).get("kind"),
                "typed_outcome_code": (details.get("outcome") or {}).get("code"),
                "grounding": details.get("grounding"),
                "coverage_status": (coverage.get("status") if isinstance(coverage, dict) else None),
                "coverage_failure": (
                    coverage.get("failure_code") if isinstance(coverage, dict) else None
                ),
                "reason": details.get("reason"),
                "answer_shape": _answer_shape(details.get("answer")),
                "tool_calls": len(evidence.tool_calls),
                "raw_path": raw_path.relative_to(repo).as_posix(),
                "raw_sha256": state["raw_sha256"],
                "started_at": evidence.started_at,
                "completed_at": evidence.completed_at,
            }
        )

    total = _metric_count(effective_rows)
    first_primary_started_at = min(
        row["started_at"] for row in effective_rows if row["source_run"] == "primary"
    )
    replacement_started_at = next(
        row["started_at"] for row in effective_rows if row["source_run"] == "replacement"
    )
    current_protocol, _ = _active_schedule(repo)
    post_data_grader_changes = _git_changes_since(
        repo, first_primary_started_at, _GRADER_SOURCE_PATHS
    )

    pairwise = [row for row in effective_rows if row["stratum"] == "pairwise2_answerable"]
    name_only_counterfactual = 0
    for row in pairwise:
        if (
            row["answer_verdict_passed"]
            and row["coverage_failure"] == "wrong_query"
            and _counterfactual_pairwise_name_gate(
                candidates[row["position"]],
                trajectories[row["position"]],
                answers[row["position"]],
                coverage_rows[row["candidate_id"]],
            )
        ):
            name_only_counterfactual += 1

    crossbody = [row for row in effective_rows if row["stratum"] == "covoting_crossbody_empty"]
    source_scope = (
        _crossbody_source_scope_audit(repo, candidates)
        if verify_source_scope
        else {
            "rows": len(crossbody),
            "complete_source_scope_impossible": None,
            "both_member_scopes_available": None,
        }
    )
    source_scope.update(
        {
            "answer_verdict_passed": sum(row["answer_verdict_passed"] for row in crossbody),
            "corpus_admissible": sum(row["corpus_admissible"] for row in crossbody),
            "frozen_grounder_rule": (
                "both scoped member record sets must be nonempty; otherwise grounding=None"
            ),
        }
    )
    reserve_scope = (
        _crossbody_source_scope_audit(repo, selection.reserve_candidates)
        if verify_source_scope
        else {
            "rows": sum(
                candidate.stratum == "covoting_crossbody_empty"
                for candidate in selection.reserve_candidates
            ),
            "complete_source_scope_impossible": None,
            "both_member_scopes_available": None,
        }
    )
    reserve_theoretical_maximum = (
        None
        if reserve_scope["complete_source_scope_impossible"] is None
        else len(selection.reserve_candidates) - reserve_scope["complete_source_scope_impossible"]
    )
    corpus_shortfall = 162 - total["corpus_admissible"]
    reserve_failure_tolerance = (
        None
        if reserve_theoretical_maximum is None
        else reserve_theoretical_maximum - corpus_shortfall
    )

    sampled_positions = {
        min(
            (row for row in effective_rows if row["stratum"] == stratum),
            key=lambda row: row["candidate_id"],
        )["position"]
        for stratum in {row["stratum"] for row in effective_rows}
    }
    sampled_positions.update(
        row["position"] for row in effective_rows if not row["answer_verdict_passed"]
    )
    audit_sample = [
        {
            key: row[key]
            for key in (
                "position",
                "source_run",
                "candidate_id",
                "route",
                "stratum",
                "answer_verdict_passed",
                "evidence_gate_passed",
                "corpus_admissible",
                "reason",
                "answer_shape",
                "tool_calls",
                "raw_path",
                "raw_sha256",
            )
        }
        for row in effective_rows
        if row["position"] in sampled_positions
    ]

    protocol_commit = _git_last_commit(
        repo, "lab/qualification/specs/u8b_gate2_scientific_protocol.json"
    )
    authorization_commit = _git_last_commit(
        repo, "lab/qualification/specs/u8b_gate2_active_primary_authorization.json"
    )
    ordering_passed = bool(
        protocol_commit
        and authorization_commit
        and datetime.fromisoformat(protocol_commit["committed_at"])
        < datetime.fromisoformat(first_primary_started_at)
        and datetime.fromisoformat(authorization_commit["committed_at"])
        < datetime.fromisoformat(first_primary_started_at)
    )
    frozen_grader_matches_current = current_protocol.grader_sha256 == primary.grader_sha256
    formal_recovery_identity_passed = frozen_grader_matches_current
    reproducible = not raw_hash_mismatches and not persisted_regrade_mismatches
    effective_complete = (
        len(effective_rows) == 162 and closure.get("effective_unknown_positions") == []
    )

    gates = [
        {
            "gate": "preregistration_ordering",
            "status": "PASS" if ordering_passed else "FAIL",
            "detail": "scientific protocol and primary authorization predate the first row",
        },
        {
            "gate": "effective_fixed_schedule",
            "status": "PASS" if effective_complete else "FAIL",
            "effective_rows": len(effective_rows),
            "unknown_rows": len(closure.get("effective_unknown_positions") or []),
        },
        {
            "gate": "raw_regrade_reproducibility",
            "status": "PASS" if reproducible else "FAIL",
            "raw_hash_mismatches": raw_hash_mismatches,
            "persisted_regrade_mismatches": persisted_regrade_mismatches,
        },
        {
            "gate": "frozen_recovery_evaluator_identity",
            "status": "PASS" if formal_recovery_identity_passed else "FAIL",
            "detail": (
                "the replacement copied the primary grader identity, but an included replay "
                "source changed after primary data and before replacement execution"
                if not formal_recovery_identity_passed
                else "replacement evaluator identity matches the frozen primary identity"
            ),
        },
        {
            "gate": "primary_result_reporting",
            "status": (
                "QUALIFIED"
                if effective_complete and reproducible and not formal_recovery_identity_passed
                else "PASS"
                if effective_complete and reproducible
                else "FAIL"
            ),
            "detail": (
                "160/162 answer verdicts are reportable under the preregistered "
                "missing-as-incorrect estimand; the stronger same-evaluator certifying-closure "
                "claim does not pass"
            ),
        },
        {
            "gate": "training_corpus_eligibility",
            "status": "PASS" if total["corpus_admissible"] == 162 else "FAIL",
            "admitted_rows": total["corpus_admissible"],
            "shortfall_rows": 162 - total["corpus_admissible"],
        },
        {
            "gate": "route_comparison",
            "status": "NOT_ELIGIBLE",
            "detail": "Claude and Tinker routes have disjoint task strata",
        },
        {
            "gate": "reserve_execution_readiness",
            "status": "BLOCKED",
            "detail": (
                f"{reserve_scope['complete_source_scope_impossible']} of "
                f"{len(selection.reserve_candidates)} reserve identities are structurally "
                "impossible under the current gate; the remaining theoretical maximum leaves "
                f"only {reserve_failure_tolerance} failures of slack against the "
                f"{corpus_shortfall}-row shortfall"
            ),
        },
        {
            "gate": "u8_completion",
            "status": "BLOCKED",
            "detail": "training corpus eligibility fails and U8C has not executed",
        },
    ]

    return {
        "schema_version": "u8b-gate2-zero-spend-analysis/v1",
        "scope": {
            "provider_calls": 0,
            "network_calls": 0,
            "training_calls": 0,
            "reserve_calls": 0,
            "round6_calls": 0,
            "spend_usd": "0.00",
        },
        "provenance": {
            "primary_protocol_sha256": primary.record_sha256,
            "recovery_closure_sha256": closure["closure_sha256"],
            "effective_rows": len(effective_rows),
            "raw_rows_regraded": len(effective_rows),
            "raw_hash_mismatches": raw_hash_mismatches,
            "persisted_regrade_mismatches": persisted_regrade_mismatches,
            "first_primary_started_at": first_primary_started_at,
            "replacement_started_at": replacement_started_at,
        },
        "ordering": {
            "protocol_commit": protocol_commit,
            "primary_authorization_commit": authorization_commit,
            "predates_first_row": ordering_passed,
        },
        "evaluator_identity": {
            "frozen_grader_sha256": primary.grader_sha256,
            "current_grader_sha256": current_protocol.grader_sha256,
            "matches": frozen_grader_matches_current,
            "post_primary_grader_source_commits": post_data_grader_changes,
            "consequence": (
                "answer-count estimand unchanged; formal same-evaluator recovery "
                "certification fails"
                if not frozen_grader_matches_current
                else "none"
            ),
        },
        "metric_warning": {
            "legacy_field": "PositionState.correct / recovery_closure.effective_correct_positions",
            "legacy_correct_means": "corpus_admissible",
            "must_not_be_reported_as": "answer_accuracy",
        },
        "results": {
            "total": total,
            "by_route": _grouped_metrics(effective_rows, ("route",)),
            "by_route_stratum": _grouped_metrics(effective_rows, ("route", "stratum")),
            "by_template": _grouped_metrics(effective_rows, ("template",)),
            "typed_outcomes": [
                {"kind": kind, "code": code, "n": count}
                for (kind, code), count in sorted(
                    Counter(
                        (row["typed_outcome_kind"], row["typed_outcome_code"])
                        for row in effective_rows
                    ).items(),
                    key=lambda item: str(item[0]),
                )
            ],
            "rejection_reasons": [
                {"reason": reason, "coverage_failure": failure, "n": count}
                for (reason, failure), count in Counter(
                    (row["reason"], row["coverage_failure"])
                    for row in effective_rows
                    if not row["corpus_admissible"]
                ).most_common()
            ],
        },
        "comparison": {
            "route_comparison_eligible": False,
            "reason": "routes_have_disjoint_task_strata",
            "permitted_interpretation": "descriptive within assigned strata only",
        },
        "raw_audit": {
            "method": "all 162 effective raw rows deterministically replayed and regraded",
            "deterministic_sample": audit_sample,
            "all_answer_failures_in_sample": True,
        },
        "structural_gate_audit": {
            "crossbody": source_scope,
            "pairwise": {
                "rows": len(pairwise),
                "answer_verdict_passed": sum(row["answer_verdict_passed"] for row in pairwise),
                "corpus_admissible": sum(row["corpus_admissible"] for row in pairwise),
                "wrong_query": sum(row["coverage_failure"] == "wrong_query" for row in pairwise),
                "exact_name_only_counterfactual_passed": name_only_counterfactual,
                "counterfactual_is_admission_authority": False,
            },
        },
        "reserve_audit": {
            "rows": len(selection.reserve_candidates),
            "by_stratum": _stratum_counts(selection.reserve_candidates),
            "crossbody": reserve_scope,
            "current_corpus_shortfall": corpus_shortfall,
            "theoretical_maximum_admissions_under_current_gate": reserve_theoretical_maximum,
            "maximum_failures_tolerated": reserve_failure_tolerance,
            "bound_is_forecast": False,
            "interpretation": (
                "The maximum excludes only source-proven impossible cross-body rows. It is an "
                "upper bound, not a prediction of model performance or admission."
            ),
        },
        "certification_gates": gates,
        "next_step": {
            "decision": "prospective_gate_repair_before_reserve",
            "why": (
                "the current gate is known to reject valid answers, 17 reserve rows are "
                "source-proven impossible, and the remaining theoretical maximum leaves only "
                "six failures of slack against the corpus shortfall"
            ),
            "required_repairs": [
                (
                    "add a prospective negative-evidence completeness rule for cross-body "
                    "empty answers"
                ),
                (
                    "bind pairwise coverage to resolved person identities and complete position "
                    "payloads rather than exact name spelling"
                ),
                (
                    "rename prospective runtime metrics so answer correctness, evidence "
                    "qualification, and corpus admission cannot collapse"
                ),
                (
                    "materialize a new grader identity for any successor; never retroactively "
                    "admit these rows under changed predicates"
                ),
                (
                    "prove the repaired predicates over the full frozen candidate universe "
                    "locally before authorizing reserve calls"
                ),
            ],
        },
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    total = report["results"]["total"]
    gates = report["certification_gates"]
    lines = [
        "# U8B Gate 2 zero-spend analysis",
        "",
        "Status: **PRIMARY RESULT QUALIFIED / TRAINING GATE FAILED / RESERVE BLOCKED**.",
        "",
        "This report is derived locally from all 162 effective raw trajectories. It made zero "
        "provider, network, training, reserve, Round-6, or other paid calls.",
        "",
        "## Result",
        "",
        "| Metric | Passed | Denominator |",
        "|---|---:|---:|",
        f"| Answer verdict | {total['answer_verdict_passed']} | {total['n']} |",
        f"| Evidence gate | {total['evidence_gate_passed']} | {total['n']} |",
        f"| Corpus admission | {total['corpus_admissible']} | {total['n']} |",
        "",
        "The historical `correct` field equals corpus admission, not answer correctness. Its "
        f"value is {total['legacy_position_correct']}; reporting that as model accuracy would "
        "be wrong.",
        "",
        "## Route and stratum results",
        "",
        "| Route | Stratum | Answer verdict | Evidence gate | Corpus admission |",
        "|---|---|---:|---:|---:|",
    ]
    for row in report["results"]["by_route_stratum"]:
        lines.append(
            f"| {row['route']} | {row['stratum']} | "
            f"{row['answer_verdict_passed']}/{row['n']} | "
            f"{row['evidence_gate_passed']}/{row['n']} | "
            f"{row['corpus_admissible']}/{row['n']} |"
        )
    crossbody = report["structural_gate_audit"]["crossbody"]
    pairwise = report["structural_gate_audit"]["pairwise"]
    reserve = report["reserve_audit"]
    lines.extend(
        [
            "",
            "These are descriptive route-specific results, not a Claude-versus-Tinker "
            "comparison: the routes received disjoint task strata.",
            "",
            "## Structural gate audit",
            "",
            f"- All {crossbody['answer_verdict_passed']} cross-body empty answers passed the "
            "task grader, but none entered the corpus. The frozen grounder requires both scoped "
            "member record sets to be nonempty. The complete frozen source proves that this is "
            f"impossible for {crossbody['complete_source_scope_impossible']}/"
            f"{crossbody['rows']} selected cross-body cases.",
            f"- {pairwise['answer_verdict_passed']}/{pairwise['rows']} pairwise answers passed "
            f"the task grader. All {pairwise['wrong_query']} successful pairwise trajectories "
            "were rejected as `wrong_query`. Replacing only the semantically equivalent "
            "find-people name spelling with the certificate's exact spelling makes "
            f"{pairwise['exact_name_only_counterfactual_passed']}/"
            f"{pairwise['wrong_query']} pass the unchanged completeness and grounding checks. "
            "This counterfactual diagnoses an exact-string gate; it does not authorize "
            "retroactive admission.",
            "",
            "## Reserve audit",
            "",
            f"The frozen reserve contains {reserve['rows']} identities. "
            f"{reserve['crossbody']['complete_source_scope_impossible']} cross-body identities "
            "are source-proven impossible under the current gate. Excluding only those rows "
            "leaves a theoretical maximum of "
            f"{reserve['theoretical_maximum_admissions_under_current_gate']} admissions for a "
            f"{reserve['current_corpus_shortfall']}-row shortfall—only "
            f"{reserve['maximum_failures_tolerated']} failures of slack. This is an upper "
            "bound, not a performance forecast.",
            "",
            "## Certification gates",
            "",
            "| Gate | Verdict |",
            "|---|---|",
        ]
    )
    for gate in gates:
        lines.append(f"| {gate['gate']} | **{gate['status']}** |")
    lines.extend(
        [
            "",
            "The answer-count result remains reportable as 160/162 because the preregistered "
            "estimand counted missing positions as incorrect. The stronger claim that the "
            "replacement closed under the identical frozen evaluator does not pass: an included "
            "replay source changed after primary data existed, while the replacement protocol "
            "copied the old grader identity.",
            "",
            "The training-corpus gate fails at 49/162, a shortfall of 113. U8 completion remains "
            "blocked.",
            "",
            "## Decision",
            "",
            "**Repair the admission contract prospectively before reserve execution.** The "
            "current gate is known to reject valid answers, and the reserve has only six rows "
            "of theoretical slack after excluding its source-proven impossible cases. Do not "
            "retroactively relabel the current 111 correct-but-rejected rows.",
            "",
            "Required successor changes:",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in report["next_step"]["required_repairs"])
    lines.append("")
    return "\n".join(lines)


def write_gate2_analysis(
    repo: Path,
    *,
    json_output: Path = DEFAULT_JSON_OUTPUT,
    markdown_output: Path = DEFAULT_MARKDOWN_OUTPUT,
    report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    repo = repo.resolve()
    report = dict(report) if report is not None else build_gate2_analysis(repo)
    json_path = json_output if json_output.is_absolute() else repo / json_output
    markdown_path = markdown_output if markdown_output.is_absolute() else repo / markdown_output
    json_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    for path, payload in (
        (json_path, canonical_json_bytes(report)),
        (markdown_path, render_markdown(report).encode()),
    ):
        try:
            atomic_write_new(path, payload)
        except FileExistsError:
            if path.read_bytes() != payload:
                raise RuntimeError(f"analysis output already exists with different bytes: {path}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--json-output", type=Path, default=DEFAULT_JSON_OUTPUT)
    parser.add_argument("--markdown-output", type=Path, default=DEFAULT_MARKDOWN_OUTPUT)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args(argv)
    report = build_gate2_analysis(args.repo)
    if not args.check_only:
        write_gate2_analysis(
            args.repo,
            json_output=args.json_output,
            markdown_output=args.markdown_output,
            report=report,
        )
    print(
        json.dumps(
            {
                "answer_verdict_passed": report["results"]["total"]["answer_verdict_passed"],
                "corpus_admissible": report["results"]["total"]["corpus_admissible"],
                "next_step": report["next_step"]["decision"],
                "external_calls": 0,
                "spend_usd": "0.00",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
