"""U5 proof-first tests for exact pairwise2 coverage before grounding."""

import copy
import json
from dataclasses import replace

import pytest
from pydantic import ValidationError

from lab.grounding import ground_answer, records_from_trajectory
from lab.qualification.coverage import (
    CoverageCertificateError,
    build_pairwise_coverage_authority,
    expectation_from_authority,
)
from lab.qualification.coverage import (
    assess_pairwise_coverage as _assess_pairwise_coverage,
)
from lab.qualification.models import CoverageAssessmentStatus, MemberUniverseCommitment

TASK = "lift.pairwise2_118house"
PARAMS = {
    "person_a": "A000001",
    "person_b": "B000002",
    "congress": "118",
    "chamber": "house",
}
PROMPT = "frozen pairwise prompt"
EXPECTED = {
    "A000001": (("us-house-118-2023-0001", "yea"), ("us-house-118-2023-0002", "nay")),
    "B000002": (("us-house-118-2023-0001", "yea"), ("us-house-118-2023-0002", "yea")),
}


def assess_pairwise_coverage(**kwargs):
    authority = kwargs.get("authority")
    kwargs.setdefault(
        "expectation", expectation_from_authority(authority) if authority is not None else None
    )
    return _assess_pairwise_coverage(**kwargs)


def _result(person_id: str, rows=None, **overrides) -> str:
    rows = list(rows if rows is not None else EXPECTED[person_id])
    payload = {
        "person_id": person_id,
        "congress": "118",
        "chamber": "house",
        "count": len(rows),
        "legend": {
            "id_prefix": "us-house-118-2023-000",
            "options": ["nay", "yea"],
            "columns": ["vote_event_id_suffix", "option_idx"],
        },
        "rows": [[event[-1], ["nay", "yea"].index(option)] for event, option in rows],
    }
    payload.update(overrides)
    return json.dumps(payload, separators=(",", ":"))


def _trajectory():
    return [
        {
            "tool": "find_people",
            "arguments": {"name": "Alpha", "congress": "118", "chamber": "house"},
            "result": json.dumps({"people": [{"person_id": "A000001"}], "count": 1}),
        },
        {
            "tool": "find_people",
            "arguments": {"name": "Beta", "congress": "118", "chamber": "house"},
            "result": json.dumps({"people": [{"person_id": "B000002"}], "count": 1}),
        },
        *[
            {
                "tool": "get_member_vote_positions",
                "arguments": {
                    "person_id": person_id,
                    "congress": "118",
                    "chamber": "house",
                },
                "result": _result(person_id),
            }
            for person_id in (PARAMS["person_a"], PARAMS["person_b"])
        ],
    ]


def _authority():
    return build_pairwise_coverage_authority(
        candidate_id="c" * 64,
        prompt=PROMPT,
        params=PARAMS,
        expected_records=EXPECTED,
        resolution_names=("Alpha", "Beta"),
        source_snapshot_sha256="1" * 64,
        u3_root_sha256="2" * 64,
        u4_root_sha256="3" * 64,
        u4_manifest_sha256="4" * 64,
    )


def test_complete_authoritative_pair_is_fully_grounded():
    trajectory = _trajectory()
    assessment, records = assess_pairwise_coverage(
        params=PARAMS, prompt=PROMPT, trajectory=trajectory, authority=_authority()
    )
    assert assessment.status == CoverageAssessmentStatus.COMPLETE
    answer = {"agreements": 1, "shared_events": 2}
    assert ground_answer(TASK, PARAMS, answer, records, coverage=assessment) == 1.0


@pytest.mark.parametrize("person_id", ["A000001", "B000002"])
@pytest.mark.parametrize("row_index", [0, 1])
def test_removing_every_relevant_record_kills_full_grounding(person_id, row_index):
    trajectory = _trajectory()
    step = next(
        item
        for item in trajectory
        if item.get("tool") == "get_member_vote_positions"
        and item["arguments"]["person_id"] == person_id
    )
    rows = list(EXPECTED[person_id])
    rows.pop(row_index)
    step["result"] = _result(person_id, rows)
    assessment, records = assess_pairwise_coverage(
        params=PARAMS, prompt=PROMPT, trajectory=trajectory, authority=_authority()
    )
    assert assessment.status != CoverageAssessmentStatus.COMPLETE
    assert (
        ground_answer(
            TASK, PARAMS, {"agreements": 1, "shared_events": 2}, records, coverage=assessment
        )
        is None
    )


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_query",
        "wrong_member",
        "wrong_congress",
        "wrong_chamber",
        "duplicate_record",
        "duplicate_query",
        "malformed_legend",
        "truncated_json",
        "tool_error",
        "extra_evidence_call",
        "has_more",
        "next_cursor",
        "next_page",
        "truncated_marker",
        "extra_evidence_tool",
        "negative_option_index",
        "boolean_count",
    ],
)
def test_scope_exhaustion_duplicate_and_shape_mutations_fail_closed(mutation):
    trajectory = _trajectory()
    calls = [item for item in trajectory if item.get("tool") == "get_member_vote_positions"]
    if mutation == "missing_query":
        trajectory.remove(calls[0])
    elif mutation == "wrong_member":
        calls[0]["arguments"]["person_id"] = "WRONG"
    elif mutation == "wrong_congress":
        calls[0]["arguments"]["congress"] = "117"
    elif mutation == "wrong_chamber":
        calls[0]["arguments"]["chamber"] = "senate"
    elif mutation == "duplicate_record":
        calls[0]["result"] = _result("A000001", [*EXPECTED["A000001"], EXPECTED["A000001"][0]])
    elif mutation == "duplicate_query":
        trajectory.append(copy.deepcopy(calls[0]))
    elif mutation == "malformed_legend":
        calls[0]["result"] = _result("A000001", legend={"options": ["yea"]})
    elif mutation == "truncated_json":
        calls[0]["result"] = calls[0]["result"][:-1]
    elif mutation == "tool_error":
        calls[0]["result"] = json.dumps({"error": "failed"})
    elif mutation == "extra_evidence_call":
        trajectory.append(copy.deepcopy(calls[0]))
    elif mutation == "has_more":
        calls[0]["result"] = _result("A000001", has_more=True)
    elif mutation in {"next_cursor", "next_page"}:
        calls[0]["result"] = _result("A000001", **{mutation: "page-2"})
    elif mutation == "truncated_marker":
        calls[0]["result"] = _result("A000001", truncated=False)
    elif mutation == "extra_evidence_tool":
        trajectory.append({"tool": "get_vote_event", "arguments": {}, "result": "{}"})
    elif mutation == "negative_option_index":
        payload = json.loads(calls[0]["result"])
        payload["rows"][0][1] = -1
        calls[0]["result"] = json.dumps(payload)
    elif mutation == "boolean_count":
        payload = json.loads(calls[0]["result"])
        payload["count"] = True
        calls[0]["result"] = json.dumps(payload)
    assessment, _ = assess_pairwise_coverage(
        params=PARAMS, prompt=PROMPT, trajectory=trajectory, authority=_authority()
    )
    assert assessment.status != CoverageAssessmentStatus.COMPLETE


def test_correct_answer_from_a_self_consistent_subset_is_not_grounded():
    trajectory = _trajectory()
    for step in trajectory:
        if step.get("tool") == "get_member_vote_positions":
            person_id = step["arguments"]["person_id"]
            step["result"] = _result(person_id, [EXPECTED[person_id][0]])
    assessment, records = assess_pairwise_coverage(
        params=PARAMS, prompt=PROMPT, trajectory=trajectory, authority=_authority()
    )
    assert assessment.status != CoverageAssessmentStatus.COMPLETE
    assert (
        ground_answer(
            TASK, PARAMS, {"agreements": 1, "shared_events": 1}, records, coverage=assessment
        )
        is None
    )


def test_irrelevant_non_evidence_does_not_change_requested_universe():
    trajectory = _trajectory()
    trajectory.append({"tool": "run_python", "arguments": {}, "result": "made up"})
    assessment, records = assess_pairwise_coverage(
        params=PARAMS, prompt=PROMPT, trajectory=trajectory, authority=_authority()
    )
    assert assessment.status == CoverageAssessmentStatus.COMPLETE
    assert len(records) == 4


def test_missing_or_substituted_authority_is_not_a_certificate():
    with pytest.raises(CoverageCertificateError):
        assess_pairwise_coverage(
            params=PARAMS, prompt=PROMPT, trajectory=_trajectory(), authority=None
        )
    wrong = _authority().model_copy(update={"candidate_id": "d" * 64})
    with pytest.raises(CoverageCertificateError):
        build_pairwise_coverage_authority(
            candidate_id="short",
            prompt=PROMPT,
            params=PARAMS,
            expected_records=EXPECTED,
            resolution_names=("Alpha", "Beta"),
            source_snapshot_sha256="1" * 64,
            u3_root_sha256="2" * 64,
            u4_root_sha256="3" * 64,
            u4_manifest_sha256="4" * 64,
        )
    assert wrong.candidate_id != _authority().candidate_id


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("candidate_id", "d" * 64),
        ("u3_root_sha256", "a" * 64),
        ("u4_root_sha256", "b" * 64),
        ("u4_manifest_sha256", "e" * 64),
    ],
)
def test_admission_expectation_rejects_self_consistent_certificate_substitution(field, replacement):
    authority = _authority()
    expectation = expectation_from_authority(authority)
    substituted = replace(
        authority,
        certificate=authority.certificate.model_copy(update={field: replacement}),
    )
    assessment, _ = assess_pairwise_coverage(
        params=PARAMS,
        prompt=PROMPT,
        trajectory=_trajectory(),
        authority=substituted,
        expectation=expectation,
    )
    assert assessment.failure_code.value == "wrong_authority"


def test_admission_expectation_rejects_source_snapshot_substitution():
    authority = _authority()
    expectation = expectation_from_authority(authority)
    members = tuple(
        member.model_copy(update={"source_snapshot_sha256": "9" * 64})
        for member in authority.certificate.members
    )
    substituted = replace(
        authority,
        certificate=authority.certificate.model_copy(update={"members": members}),
    )
    assessment, _ = assess_pairwise_coverage(
        params=PARAMS,
        prompt=PROMPT,
        trajectory=_trajectory(),
        authority=substituted,
        expectation=expectation,
    )
    assert assessment.failure_code.value == "wrong_authority"


@pytest.mark.parametrize(
    "mutation",
    [
        "wrong_name",
        "swapped_order",
        "extra_argument",
        "canonical_id",
        "error_success",
        "has_more",
    ],
)
def test_resolution_query_identity_is_exact_and_ordered(mutation):
    trajectory = _trajectory()
    calls = [step for step in trajectory if step["tool"] == "find_people"]
    if mutation == "wrong_name":
        calls[0]["arguments"]["name"] = "Wrong"
    elif mutation == "swapped_order":
        trajectory[0], trajectory[1] = trajectory[1], trajectory[0]
    elif mutation == "extra_argument":
        calls[0]["arguments"]["limit"] = 1
    elif mutation == "canonical_id":
        calls[0]["arguments"]["name"] = "A000001"
    elif mutation == "error_success":
        payload = json.loads(calls[0]["result"])
        payload["error"] = "backend unavailable"
        calls[0]["result"] = json.dumps(payload)
    elif mutation == "has_more":
        payload = json.loads(calls[0]["result"])
        payload["has_more"] = True
        calls[0]["result"] = json.dumps(payload)
    assessment, _ = assess_pairwise_coverage(
        params=PARAMS, prompt=PROMPT, trajectory=trajectory, authority=_authority()
    )
    assert assessment.status != CoverageAssessmentStatus.COMPLETE


def test_query_identity_and_exhaustion_are_certificate_authority_not_model_claims():
    authority = _authority()
    bad_member = authority.certificate.members[0].model_copy(
        update={"query_identity_sha256": "f" * 64}
    )
    bad_certificate = authority.certificate.model_copy(
        update={"members": (bad_member, authority.certificate.members[1])}
    )
    bad_authority = replace(authority, certificate=bad_certificate)
    assessment, _ = assess_pairwise_coverage(
        params=PARAMS,
        prompt=PROMPT,
        trajectory=_trajectory(),
        authority=bad_authority,
        expectation=expectation_from_authority(authority),
    )
    assert assessment.status != CoverageAssessmentStatus.COMPLETE
    bad_exhaustion_member = authority.certificate.members[0].model_copy(
        update={"exhaustion_proof_sha256": "e" * 64}
    )
    bad_exhaustion_certificate = authority.certificate.model_copy(
        update={"members": (bad_exhaustion_member, authority.certificate.members[1])}
    )
    bad_exhaustion_authority = replace(authority, certificate=bad_exhaustion_certificate)
    assessment, _ = assess_pairwise_coverage(
        params=PARAMS,
        prompt=PROMPT,
        trajectory=_trajectory(),
        authority=bad_exhaustion_authority,
    )
    assert assessment.status != CoverageAssessmentStatus.COMPLETE
    with pytest.raises(ValidationError, match="exhaustion mode"):
        MemberUniverseCommitment(
            **{
                **authority.certificate.members[0].model_dump(mode="python"),
                "exhaustion_mode": "missing",
            }
        )


def test_legacy_pairwise2_records_never_gain_certified_grounding():
    records = records_from_trajectory(_trajectory())
    assert (
        ground_answer(TASK, PARAMS, {"agreements": 1, "shared_events": 2}, records, coverage=None)
        is None
    )
