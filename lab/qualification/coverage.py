"""Strict evaluator-resolved coverage authority for Phase-1 pairwise2 grounding."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import ValidationError

from .canonical import sha256_digest
from .models import (
    CoverageAssessment,
    CoverageAssessmentStatus,
    CoverageFailureCode,
    MemberUniverseCommitment,
    PairwiseCoverageCertificate,
    PairwiseCoverageExpectation,
    ResolutionQueryCommitment,
)

TASK_ID = "lift.pairwise2_118house"
REQUESTED_WINDOW = "all_roll_call_votes_on_bills_and_resolutions"
POSITION_TOOL = "get_member_vote_positions"
_POSITION_COLUMNS = ["vote_event_id_suffix", "option_idx"]
_CONTINUATION_KEYS = frozenset({"truncated", "has_more", "next_cursor", "next_page"})
_EXHAUSTION_CONTRACT = {
    "encoder": "get_member_vote_positions/compact/v1",
    "pagination": "none",
    "query": "all_bill_linked_roll_calls_ordered_by_vote_event_id/v1",
    "response": "single_complete_json_object",
}
_VERIFIED_REGISTRY_TOKEN = object()


class CoverageCertificateError(ValueError):
    pass


@dataclass(frozen=True)
class CoverageRegistryPaths:
    root_path: Path
    bundle_path: Path
    store_path: Path
    repo: Path
    # Successor qualification units may verify an immutable predecessor against
    # the exact commit that produced it. Runtime generation must reject this
    # escape hatch and verify against the executing tree instead.
    authority_commit: str | None = None
    authority_kind: Literal["historical_u5", "u5_successor"] = "historical_u5"


@dataclass(frozen=True)
class ResolvedPairwiseCoverageAuthority:
    certificate: PairwiseCoverageCertificate
    expected_records: tuple[tuple[str, str, str], ...]

    @property
    def candidate_id(self) -> str:
        return self.certificate.candidate_id

    def model_copy(self, *, update: dict[str, Any]):
        certificate = self.certificate.model_copy(update=update)
        return replace(self, certificate=certificate)


@dataclass(frozen=True)
class VerifiedCoverageBinding:
    authority: ResolvedPairwiseCoverageAuthority
    expectation: PairwiseCoverageExpectation
    # Independently recomputed U5 item authority. Replay must never grade a
    # persisted row against its own mutable gold payload.
    expected_answer: dict[str, int] | None = None


@dataclass(frozen=True)
class VerifiedCoverageRegistry:
    """Coverage bindings loaded only after complete offline U5 verification."""

    root_sha256: str
    manifest_sha256: str
    _bindings: Mapping[str, VerifiedCoverageBinding]
    _verification_token: object = field(repr=False, compare=False)
    _identity_index: Mapping[tuple, str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._verification_token is not _VERIFIED_REGISTRY_TOKEN:
            raise CoverageCertificateError("coverage registry lacks a verifier receipt")
        if len(self._bindings) != 53:
            raise CoverageCertificateError("verified U5 registry requires exactly 53 bindings")
        if any(
            key != binding.authority.candidate_id
            or binding.expectation != expectation_from_authority(binding.authority)
            for key, binding in self._bindings.items()
        ):
            raise CoverageCertificateError("verified U5 registry contains an inconsistent binding")
        index = {}
        for candidate_id, binding in self._bindings.items():
            certificate = binding.authority.certificate
            key = (
                certificate.task_id,
                certificate.prompt_sha256,
                certificate.ordered_people,
                certificate.congress,
                certificate.chamber,
                certificate.requested_window,
            )
            if key in index:
                raise CoverageCertificateError("verified U5 registry identity index is ambiguous")
            index[key] = candidate_id
        object.__setattr__(self, "_bindings", MappingProxyType(dict(self._bindings)))
        object.__setattr__(self, "_identity_index", MappingProxyType(index))

    def resolve(self, candidate_id: str | None) -> VerifiedCoverageBinding:
        if candidate_id is None or candidate_id not in self._bindings:
            raise CoverageCertificateError("candidate is absent from the adopted U5 closure")
        return self._bindings[candidate_id]

    def resolve_instance(
        self, *, task_id: str, prompt: str, params: Mapping[str, Any]
    ) -> VerifiedCoverageBinding:
        key = (
            task_id,
            sha256_digest(prompt),
            (params.get("person_a"), params.get("person_b")),
            params.get("congress"),
            params.get("chamber"),
            REQUESTED_WINDOW,
        )
        candidate_id = self._identity_index.get(key)
        if candidate_id is None:
            raise CoverageCertificateError(
                "instance identity is absent from the adopted U5 closure"
            )
        return self._bindings[candidate_id]


def load_verified_u5_coverage_registry(
    *,
    root_path: Path,
    bundle_path: Path,
    store_path: Path,
    repo: Path,
    authority_commit: str | None = None,
) -> VerifiedCoverageRegistry:
    """Restore and fully verify an adopted U5 closure before exposing any binding."""
    from .store import LocalAuthorityStore
    from .verify_u5 import restore_portable_bundle, verify_u5_evidence_root

    store = LocalAuthorityStore(store_path)
    restore_portable_bundle(bundle_path, store, root_path)
    root, manifest, _ = verify_u5_evidence_root(
        root_path,
        store,
        repo=repo.resolve(),
        authority_commit=authority_commit,
    )
    return _registry_from_verified_u5(root_path, store, root, manifest)


def load_verified_u5_successor_coverage_registry(
    *,
    root_path: Path,
    bundle_path: Path,
    store_path: Path,
    repo: Path,
) -> VerifiedCoverageRegistry:
    """Restore and fully verify the append-only U5r1 successor coverage closure."""
    from .store import LocalAuthorityStore
    from .verify_u5_successor import (
        restore_portable_bundle,
        verify_u5_successor_evidence_root,
    )

    store = LocalAuthorityStore(store_path)
    restore_portable_bundle(bundle_path, store, root_path)
    root, manifest, _ = verify_u5_successor_evidence_root(
        root_path,
        store,
        repo=repo.resolve(),
    )
    return _registry_from_verified_u5(root_path, store, root, manifest)


def _registry_from_verified_u5(root_path, store, root, manifest) -> VerifiedCoverageRegistry:
    from .canonical import canonical_json_bytes, sha256_bytes
    from .source_snapshot import canonical_document_bytes
    from .u5_evidence import U5CoverageAssessmentSet

    assessment_payload = store.get_bytes(manifest.assessments)
    assessment_set = U5CoverageAssessmentSet.model_validate_json(assessment_payload)
    assessment_by_id = {item.candidate_id: item for item in assessment_set.items}
    bindings: dict[str, VerifiedCoverageBinding] = {}
    for item in manifest.coverage_bindings:
        certificate_payload = store.get_bytes(item.certificate)
        certificate = PairwiseCoverageCertificate.model_validate_json(certificate_payload)
        if certificate_payload != canonical_document_bytes(certificate):
            raise CoverageCertificateError("U5 certificate bytes are noncanonical")
        records_payload = store.get_bytes(item.expected_records)
        decoded = json.loads(records_payload)
        if records_payload != canonical_json_bytes(decoded):
            raise CoverageCertificateError("U5 expected-record bytes are noncanonical")
        try:
            records = tuple(tuple(str(value) for value in row) for row in decoded)
        except TypeError as exc:
            raise CoverageCertificateError("U5 expected records are malformed") from exc
        if any(len(row) != 3 for row in records):
            raise CoverageCertificateError("U5 expected records are malformed")
        authority = ResolvedPairwiseCoverageAuthority(
            certificate=certificate,
            expected_records=records,
        )
        if certificate.candidate_id != item.candidate_id:
            raise CoverageCertificateError("U5 binding candidate differs from certificate")
        bindings[item.candidate_id] = VerifiedCoverageBinding(
            authority=authority,
            expectation=expectation_from_authority(authority),
            expected_answer=dict(assessment_by_id[item.candidate_id].recomputed_answer),
        )
    if len(bindings) != 53:
        raise CoverageCertificateError("adopted U5 closure lacks the exact candidate population")
    return VerifiedCoverageRegistry(
        root_sha256=sha256_bytes(root_path.read_bytes()),
        manifest_sha256=root.evidence_manifest.sha256,
        _bindings=bindings,
        _verification_token=_VERIFIED_REGISTRY_TOKEN,
    )


def _query_identity(person_id: str, congress: str, chamber: str) -> str:
    return sha256_digest(
        {
            "arguments": {
                "chamber": chamber,
                "congress": congress,
                "person_id": person_id,
            },
            "query_semantics": "all_bill_linked_roll_calls_ordered_by_vote_event_id/v1",
            "tool": POSITION_TOOL,
        }
    )


def _resolution_query_identity(name: str, congress: str, chamber: str) -> str:
    return sha256_digest(
        {
            "arguments": {"name": name, "congress": congress, "chamber": chamber},
            "query_semantics": "exact_people_resolution/v1",
            "tool": "find_people",
        }
    )


def _exhaustion_proof_identity() -> str:
    return sha256_digest(_EXHAUSTION_CONTRACT)


def exact_count_gate(*, observed_count: int, expected_count: int) -> bool:
    """Production cardinality predicate, exposed so every deletion can exercise it."""
    return observed_count == expected_count


def coverage_failure_owner(code: CoverageFailureCode | None) -> str:
    if code in {
        CoverageFailureCode.MISSING_QUERY,
        CoverageFailureCode.DUPLICATE_QUERY,
        CoverageFailureCode.EXTRA_EVIDENCE,
        CoverageFailureCode.WRONG_QUERY,
    }:
        return "model"
    if code in {
        CoverageFailureCode.WRONG_PERSON,
        CoverageFailureCode.DUPLICATE_RECORD,
        CoverageFailureCode.MALFORMED_PAYLOAD,
        CoverageFailureCode.TRUNCATED_PAYLOAD,
        CoverageFailureCode.TOOL_ERROR,
        CoverageFailureCode.MISSING_EXHAUSTION,
        CoverageFailureCode.COUNT_MISMATCH,
        CoverageFailureCode.EVENT_SET_MISMATCH,
        CoverageFailureCode.RECORD_SET_MISMATCH,
        CoverageFailureCode.RECOMPUTATION_MISMATCH,
    }:
        return "tool"
    return "apparatus"


def _canonical_member_records(person_id: str, records: Any) -> tuple[tuple[str, str, str], ...]:
    try:
        tagged = tuple(sorted((person_id, str(event), str(option)) for event, option in records))
    except (TypeError, ValueError) as exc:
        raise CoverageCertificateError("member records must be event/option pairs") from exc
    if not tagged or len({event for _, event, _ in tagged}) != len(tagged):
        raise CoverageCertificateError("member universe must be nonempty with unique event ids")
    if any(
        not event or option not in {"yea", "nay", "present", "not_voting"}
        for _, event, option in tagged
    ):
        raise CoverageCertificateError("member universe contains an invalid event or option")
    return tagged


def build_pairwise_coverage_authority(
    *,
    candidate_id: str,
    prompt: str,
    params: dict[str, Any],
    expected_records: dict[str, Any],
    resolution_names: tuple[str, str],
    source_snapshot_sha256: str,
    u3_root_sha256: str,
    u4_root_sha256: str,
    u4_manifest_sha256: str,
) -> ResolvedPairwiseCoverageAuthority:
    people = (params.get("person_a"), params.get("person_b"))
    if (
        any(not isinstance(person, str) or not person for person in people)
        or people[0] == people[1]
    ):
        raise CoverageCertificateError("pairwise authority requires two distinct resolved people")
    congress, chamber = params.get("congress"), params.get("chamber")
    if not isinstance(congress, str) or not isinstance(chamber, str):
        raise CoverageCertificateError("pairwise authority requires a string Congress and chamber")
    if len(resolution_names) != 2 or any(
        not isinstance(name, str) or not name for name in resolution_names
    ):
        raise CoverageCertificateError("pairwise authority requires two exact resolution names")
    tagged_by_person = []
    commitments = []
    for person_id in people:
        if person_id not in expected_records:
            raise CoverageCertificateError(f"missing expected universe for {person_id}")
        tagged = _canonical_member_records(person_id, expected_records[person_id])
        tagged_by_person.append(tagged)
        commitments.append(
            MemberUniverseCommitment(
                person_id=person_id,
                congress=congress,
                chamber=chamber,
                query_identity_sha256=_query_identity(person_id, congress, chamber),
                event_set_sha256=sha256_digest(tuple(row[1] for row in tagged)),
                record_set_sha256=sha256_digest(tagged),
                record_count=len(tagged),
                exhaustion_proof_sha256=_exhaustion_proof_identity(),
                source_snapshot_sha256=source_snapshot_sha256,
            )
        )
    union = tuple(sorted((*tagged_by_person[0], *tagged_by_person[1])))
    try:
        certificate = PairwiseCoverageCertificate(
            candidate_id=candidate_id,
            task_id=TASK_ID,
            prompt_sha256=sha256_digest(prompt),
            ordered_people=people,
            resolution_queries=tuple(
                ResolutionQueryCommitment(
                    person_id=person_id,
                    name=name,
                    congress=congress,
                    chamber=chamber,
                    query_identity_sha256=_resolution_query_identity(name, congress, chamber),
                )
                for person_id, name in zip(people, resolution_names, strict=True)
            ),
            congress=congress,
            chamber=chamber,
            requested_window=REQUESTED_WINDOW,
            members=tuple(commitments),
            expected_tagged_union_count=len(union),
            expected_tagged_union_sha256=sha256_digest(union),
            recomputation_evidence_sha256=sha256_digest(union),
            u3_root_sha256=u3_root_sha256,
            u4_root_sha256=u4_root_sha256,
            u4_manifest_sha256=u4_manifest_sha256,
        )
    except ValidationError as exc:
        raise CoverageCertificateError(f"invalid pairwise coverage certificate: {exc}") from exc
    return ResolvedPairwiseCoverageAuthority(certificate=certificate, expected_records=union)


def expectation_from_authority(
    authority: ResolvedPairwiseCoverageAuthority,
) -> PairwiseCoverageExpectation:
    certificate = authority.certificate
    return PairwiseCoverageExpectation(
        candidate_id=certificate.candidate_id,
        certificate_sha256=sha256_digest(certificate),
        source_snapshot_sha256=certificate.members[0].source_snapshot_sha256,
        u3_root_sha256=certificate.u3_root_sha256,
        u4_root_sha256=certificate.u4_root_sha256,
        u4_manifest_sha256=certificate.u4_manifest_sha256,
    )


def _failure(
    certificate: PairwiseCoverageCertificate,
    code: CoverageFailureCode,
    *,
    count: int = 0,
    observed: tuple[tuple[str, str, str], ...] = (),
) -> CoverageAssessment:
    status = (
        CoverageAssessmentStatus.INCOMPLETE
        if code in {CoverageFailureCode.MISSING_QUERY, CoverageFailureCode.COUNT_MISMATCH}
        else CoverageAssessmentStatus.INVALID
    )
    return CoverageAssessment(
        certificate_sha256=sha256_digest(certificate),
        status=status,
        failure_code=code,
        observed_tagged_union_count=count,
        observed_tagged_union_sha256=sha256_digest(observed) if observed else None,
    )


def _strict_json_object(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise CoverageCertificateError("tool observation is not text")

    def hook(pairs):
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise CoverageCertificateError("tool observation has duplicate JSON keys")
        return dict(pairs)

    try:
        value = json.loads(raw, object_pairs_hook=hook)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise CoverageCertificateError("tool observation is truncated or malformed JSON") from exc
    if not isinstance(value, dict):
        raise CoverageCertificateError("tool observation is not a JSON object")
    return value


def _decode_position_call(
    call: dict[str, Any], commitment: MemberUniverseCommitment
) -> tuple[tuple[str, str, str], ...]:
    if (
        _query_identity(commitment.person_id, commitment.congress, commitment.chamber)
        != commitment.query_identity_sha256
    ):
        raise CoverageCertificateError("frozen position query identity differs")
    expected_args = {
        "person_id": commitment.person_id,
        "congress": commitment.congress,
        "chamber": commitment.chamber,
    }
    if call.get("arguments") != expected_args:
        raise CoverageCertificateError("position query identity or scope differs")
    payload = _strict_json_object(call.get("result"))
    if "error" in payload:
        raise RuntimeError("position tool returned an error")
    if _CONTINUATION_KEYS.intersection(payload):
        raise CoverageCertificateError("position payload contains a continuation marker")
    if commitment.exhaustion_proof_sha256 != _exhaustion_proof_identity():
        raise CoverageCertificateError("position payload lacks the adopted exhaustion proof")
    if payload.get("person_id") != commitment.person_id:
        raise CoverageCertificateError("position response person differs")
    if (
        payload.get("congress") != commitment.congress
        or payload.get("chamber") != commitment.chamber
    ):
        raise CoverageCertificateError("position response scope differs")
    legend = payload.get("legend")
    rows = payload.get("rows")
    if not isinstance(legend, dict) or not isinstance(rows, list):
        raise CoverageCertificateError("position payload lacks legend or rows")
    if legend.get("columns") != _POSITION_COLUMNS:
        raise CoverageCertificateError("position legend columns differ")
    prefix, options = legend.get("id_prefix"), legend.get("options")
    if not isinstance(prefix, str) or not isinstance(options, list) or not options:
        raise CoverageCertificateError("position legend is malformed")
    if len(options) != len(set(options)) or any(
        option not in {"yea", "nay", "present", "not_voting"} for option in options
    ):
        raise CoverageCertificateError("position legend options are invalid")
    decoded = []
    try:
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                raise CoverageCertificateError("position row is malformed")
            suffix, option_index = row
            if (
                not isinstance(suffix, str)
                or isinstance(option_index, bool)
                or not isinstance(option_index, int)
                or option_index < 0
            ):
                raise CoverageCertificateError("position row types are invalid")
            decoded.append((commitment.person_id, prefix + suffix, options[option_index]))
    except IndexError as exc:
        raise CoverageCertificateError("position legend index is invalid") from exc
    count = payload.get("count")
    if isinstance(count, bool) or not isinstance(count, int) or count != len(decoded):
        raise CoverageCertificateError("position count is inconsistent")
    if len({event for _, event, _ in decoded}) != len(decoded):
        raise CoverageCertificateError("position payload contains duplicate events")
    return tuple(sorted(decoded))


def _resolution_failure(
    trajectory: list[dict], certificate: PairwiseCoverageCertificate
) -> CoverageFailureCode | None:
    calls = [step for step in trajectory if step.get("tool") == "find_people"]
    if len(calls) < 2:
        return CoverageFailureCode.MISSING_QUERY
    if len(calls) > 2:
        return CoverageFailureCode.DUPLICATE_QUERY
    for step, commitment in zip(calls, certificate.resolution_queries, strict=True):
        try:
            payload = _strict_json_object(step.get("result"))
        except CoverageCertificateError:
            return CoverageFailureCode.MALFORMED_PAYLOAD
        if "error" in payload:
            return CoverageFailureCode.TOOL_ERROR
        if _CONTINUATION_KEYS.intersection(payload):
            return CoverageFailureCode.TRUNCATED_PAYLOAD
        people = payload.get("people")
        count = payload.get("count")
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or count != 1
            or not isinstance(people, list)
            or len(people) != 1
        ):
            return CoverageFailureCode.MALFORMED_PAYLOAD
        args = step.get("arguments")
        expected_args = {
            "name": commitment.name,
            "congress": commitment.congress,
            "chamber": commitment.chamber,
        }
        if args != expected_args:
            return CoverageFailureCode.WRONG_QUERY
        if commitment.query_identity_sha256 != _resolution_query_identity(**expected_args):
            return CoverageFailureCode.WRONG_QUERY
        person_id = people[0].get("person_id") if isinstance(people[0], dict) else None
        if person_id != commitment.person_id:
            return CoverageFailureCode.WRONG_PERSON
    return None


def assess_pairwise_coverage(
    *,
    params: dict[str, Any],
    prompt: str,
    trajectory: list[dict] | None,
    authority: ResolvedPairwiseCoverageAuthority | None,
    expectation: PairwiseCoverageExpectation | None,
) -> tuple[CoverageAssessment, list[dict[str, Any]]]:
    if authority is None or expectation is None:
        raise CoverageCertificateError("pairwise2 grounding requires evaluator-resolved authority")
    certificate = authority.certificate
    if expectation_from_authority(authority) != expectation:
        return _failure(certificate, CoverageFailureCode.WRONG_AUTHORITY), []
    if any(
        member.source_snapshot_sha256 != expectation.source_snapshot_sha256
        for member in certificate.members
    ):
        return _failure(certificate, CoverageFailureCode.WRONG_AUTHORITY), []
    if certificate.task_id != TASK_ID:
        return _failure(certificate, CoverageFailureCode.WRONG_TASK), []
    if certificate.requested_window != REQUESTED_WINDOW:
        return _failure(certificate, CoverageFailureCode.WRONG_SCOPE), []
    if certificate.prompt_sha256 != sha256_digest(prompt):
        return _failure(certificate, CoverageFailureCode.WRONG_PROMPT), []
    if (
        tuple((params or {}).get(key) for key in ("person_a", "person_b"))
        != certificate.ordered_people
        or params.get("congress") != certificate.congress
        or params.get("chamber") != certificate.chamber
    ):
        return _failure(certificate, CoverageFailureCode.WRONG_SCOPE), []
    steps = [step for step in trajectory or [] if isinstance(step, dict)]
    allowed_tools = {"find_people", POSITION_TOOL, "run_python", "submit_answer"}
    if any(step.get("tool") not in allowed_tools for step in steps):
        return _failure(certificate, CoverageFailureCode.EXTRA_EVIDENCE), []
    resolution_failure = _resolution_failure(steps, certificate)
    if resolution_failure is not None:
        return _failure(certificate, resolution_failure), []
    position_calls = [step for step in steps if step.get("tool") == POSITION_TOOL]
    if len(position_calls) < 2:
        return _failure(certificate, CoverageFailureCode.MISSING_QUERY), []
    if len(position_calls) > 2:
        return _failure(certificate, CoverageFailureCode.DUPLICATE_QUERY), []
    observed_parts = []
    for commitment in certificate.members:
        matching = [
            call
            for call in position_calls
            if isinstance(call.get("arguments"), dict)
            and call["arguments"].get("person_id") == commitment.person_id
        ]
        if len(matching) != 1:
            code = (
                CoverageFailureCode.MISSING_QUERY
                if not matching
                else CoverageFailureCode.DUPLICATE_QUERY
            )
            return _failure(certificate, code), []
        expected_args = {
            "person_id": commitment.person_id,
            "congress": commitment.congress,
            "chamber": commitment.chamber,
        }
        if matching[0].get("arguments") != expected_args:
            return _failure(certificate, CoverageFailureCode.WRONG_QUERY), []
        try:
            decoded = _decode_position_call(matching[0], commitment)
        except RuntimeError:
            return _failure(certificate, CoverageFailureCode.TOOL_ERROR), []
        except CoverageCertificateError as exc:
            code = (
                CoverageFailureCode.TRUNCATED_PAYLOAD
                if "truncated" in str(exc)
                else CoverageFailureCode.MALFORMED_PAYLOAD
            )
            return _failure(certificate, code), []
        if not exact_count_gate(
            observed_count=len(decoded), expected_count=commitment.record_count
        ):
            return _failure(
                certificate,
                CoverageFailureCode.COUNT_MISMATCH,
                count=len(decoded),
                observed=decoded,
            ), []
        if sha256_digest(tuple(row[1] for row in decoded)) != commitment.event_set_sha256:
            return _failure(
                certificate,
                CoverageFailureCode.EVENT_SET_MISMATCH,
                count=len(decoded),
                observed=decoded,
            ), []
        if sha256_digest(decoded) != commitment.record_set_sha256:
            return _failure(
                certificate,
                CoverageFailureCode.RECORD_SET_MISMATCH,
                count=len(decoded),
                observed=decoded,
            ), []
        observed_parts.extend(decoded)
    observed = tuple(sorted(observed_parts))
    if observed != authority.expected_records:
        return _failure(
            certificate,
            CoverageFailureCode.RECORD_SET_MISMATCH,
            count=len(observed),
            observed=observed,
        ), []
    if (
        len(observed) != certificate.expected_tagged_union_count
        or sha256_digest(observed) != certificate.expected_tagged_union_sha256
    ):
        return _failure(
            certificate,
            CoverageFailureCode.EVENT_SET_MISMATCH,
            count=len(observed),
            observed=observed,
        ), []
    assessment = CoverageAssessment(
        certificate_sha256=sha256_digest(certificate),
        status=CoverageAssessmentStatus.COMPLETE,
        observed_tagged_union_count=len(observed),
        observed_tagged_union_sha256=sha256_digest(observed),
        recomputation_evidence_sha256=sha256_digest(observed),
    )
    records = [
        {
            "person_id": person_id,
            "vote_event_id": event_id,
            "option": option,
            "congress": certificate.congress,
            "chamber": certificate.chamber,
        }
        for person_id, event_id, option in observed
    ]
    return assessment, records
