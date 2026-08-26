from __future__ import annotations

from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.u8b_party_training_stratum_correction import (
    AUTHORITY_PATH,
    FROZEN_SOURCE_COUNTS,
    FROZEN_SOURCE_SNAPSHOT_SHA256,
    SUCCESSOR_RECORD_PATH,
    PartyDecision,
    PartyTrainingCorrectionAuthority,
    PartyTrainingSuccessorManifest,
    StratumResult,
    SuccessorTransform,
    build_authority,
    classify_party_fact,
    load_verified_successor,
    verify_manifest_exact,
    verify_transform_outputs,
)

REPO = Path(__file__).resolve().parents[2]


def _source(*, terminal_ambiguity: bool = False, include_target_span: bool = True):
    rows = [
        {
            "source_type": "person",
            "person_id": "A000367",
            "name": "Example",
            "stale_people_party": "R",
        },
        {
            "source_type": "represented_party_span",
            "person_id": "A000367",
            "start_date": "2010-01-01",
            "end_date": "2020-01-01",
            "party": "R",
        },
        {
            "source_type": "represented_party_span",
            "person_id": "A000367",
            "start_date": "2020-01-01",
            "end_date": "2030-01-01",
            "party": "L",
        },
        {
            "source_type": "person_vote",
            "person_id": "A000367",
            "vote_event_id": "event-before",
            "vote_date": "2019-01-10",
            "vote_year": 2019,
            "chamber": "house",
        },
        {
            "source_type": "person_vote",
            "person_id": "A000367",
            "vote_event_id": "event-after",
            "vote_date": "2020-02-10",
            "vote_year": 2020,
            "chamber": "house",
        },
    ]
    if terminal_ambiguity:
        rows.append(
            {
                "source_type": "represented_party_span",
                "person_id": "A000367",
                "start_date": "2029-01-01",
                "end_date": "2030-01-01",
                "party": "I",
            }
        )
    if not include_target_span:
        rows = [
            row
            for row in rows
            if not (
                row["source_type"] == "represented_party_span" and row["party"] == "R"
            )
        ]
    return rows


def test_stale_people_party_is_not_terminal_authority() -> None:
    evidence = classify_party_fact(
        person_id="A000367", vote_event_id="event-after", source_rows=_source()
    )
    assert evidence.stale_people_party == "R"
    assert evidence.terminal_parties == ("L",)
    assert evidence.asof_parties == ("L",)
    assert evidence.canonical_kind == "control"


def test_terminal_span_ambiguity_fails_closed() -> None:
    evidence = classify_party_fact(
        person_id="A000367",
        vote_event_id="event-after",
        source_rows=_source(terminal_ambiguity=True),
    )
    assert evidence.canonical_kind is None
    assert evidence.exclusion_reason == "ambiguous_terminal_party"


def test_missing_asof_span_fails_closed() -> None:
    evidence = classify_party_fact(
        person_id="A000367",
        vote_event_id="event-before",
        source_rows=_source(include_target_span=False),
    )
    assert evidence.canonical_kind is None
    assert evidence.exclusion_reason == "missing_asof_span"


def test_switcher_requires_multiple_resolved_parties_in_same_year() -> None:
    rows = _source()
    rows[1]["end_date"] = "2020-07-01"
    rows[2]["start_date"] = "2020-07-01"
    rows[3]["vote_year"] = 2020
    rows[3]["vote_date"] = "2020-01-10"
    rows[4]["vote_date"] = "2020-08-10"
    switched = classify_party_fact(
        person_id="A000367", vote_event_id="event-before", source_rows=rows
    )
    assert switched.switch_year is True
    assert switched.canonical_kind == "switcher"

    rows = [row for row in rows if row.get("vote_event_id") != "event-after"]
    not_switched = classify_party_fact(
        person_id="A000367", vote_event_id="event-before", source_rows=rows
    )
    assert not_switched.switch_year is False
    assert not_switched.canonical_kind is None
    assert not_switched.exclusion_reason == "asof_differs_from_terminal_outside_switch_year"


def test_authority_is_exact_retrospective_and_has_no_output_counts() -> None:
    stored = REPO / AUTHORITY_PATH
    authority = build_authority(REPO)
    assert stored.read_bytes() == canonical_json_bytes(authority)
    assert PartyTrainingCorrectionAuthority.model_validate_json(stored.read_bytes()) == authority
    assert authority.classification_status == "RETROSPECTIVE/OBSERVED_BEFORE_COMMIT"
    assert authority.output_counts_preregistered is False
    assert authority.frozen_source_counts == FROZEN_SOURCE_COUNTS
    assert authority.frozen_source_snapshot_sha256 == FROZEN_SOURCE_SNAPSHOT_SHA256
    assert authority.successor_generated is False
    assert authority.provider_calls == authority.model_calls == authority.training_calls == 0


def test_source_omission_and_substitution_change_fingerprint() -> None:
    rows = _source()
    original = sha256_bytes(
        b"".join(canonical_json_bytes(row) + b"\n" for row in rows)
    )
    omitted = rows[1:]
    substituted = [dict(row) for row in rows]
    substituted[0]["stale_people_party"] = "mutated"
    assert sha256_bytes(
        b"".join(canonical_json_bytes(row) + b"\n" for row in omitted)
    ) != original
    assert sha256_bytes(
        b"".join(canonical_json_bytes(row) + b"\n" for row in substituted)
    ) != original


def test_transform_verifier_rejects_action_and_successor_mutations() -> None:
    row = {"key": ["party:refusal:x"], "n_tokens": 1}
    decision = PartyDecision(
        predecessor_row_index=0,
        predecessor_instance_id="party:refusal:x",
        predecessor_row_sha256="0" * 64,
        declared_kind="refusal",
        evidence=None,
        submitted_party=None,
        action="preserve_refusal",
        successor_kind="refusal",
        reason="refusal_row_preserved_exactly",
        successor_instance_id="party:refusal:x",
        successor_row_sha256="1" * 64,
    )
    expected = SuccessorTransform(
        successor_rows=[row],
        decisions=(decision,),
        non_party_rows=0,
        refusal_rows=1,
        excluded_party_rows=0,
        reclassified_control_to_switcher=0,
        reclassified_switcher_to_control=0,
        strata=(StratumResult(
            stratum="party_at_vote_refusal",
            target_rows=100,
            retained_rows=1,
            shortfall_rows=99,
        ),),
        successor_n_tokens=1,
    )
    with pytest.raises(ValueError, match="decision ledger"):
        verify_transform_outputs(
            expected,
            decisions=(decision.model_copy(update={"action": "exclude"}),),
            successor_rows=[row],
        )
    with pytest.raises(ValueError, match="successor corpus"):
        verify_transform_outputs(
            expected,
            decisions=(decision,),
            successor_rows=[{**row, "n_tokens": 2}],
        )


def test_manifest_verifier_rejects_accounting_mutation() -> None:
    manifest = PartyTrainingSuccessorManifest(
        authority_commit_sha="0" * 40,
        authority_record_sha256="1" * 64,
        predecessor_record_sha256="2" * 64,
        predecessor_corpus_sha256="3" * 64,
        source_snapshot_sha256="4" * 64,
        decisions_sha256="5" * 64,
        corrected_corpus_v2_sha256="6" * 64,
        predecessor_rows=1,
        successor_rows=1,
        successor_n_tokens=1,
        non_party_rows=0,
        refusal_rows=1,
        excluded_party_rows=0,
        reclassified_control_to_switcher=0,
        reclassified_switcher_to_control=0,
        strata=(),
        total_future_topup_rows=0,
    )
    with pytest.raises(ValueError, match="manifest differs"):
        verify_manifest_exact(
            manifest.model_copy(update={"successor_n_tokens": 2}), manifest
        )


@pytest.mark.skipif(
    not (REPO / SUCCESSOR_RECORD_PATH).exists(),
    reason="successor verification activates after the one permitted local build",
)
def test_successor_artifact_and_predecessor_bindings_are_exact() -> None:
    record = load_verified_successor(REPO)
    assert record.predecessor_rows == 1187
    assert record.successor_rows == 1160
    assert record.excluded_party_rows == 27
    assert record.reclassified_control_to_switcher == 2
    assert record.reclassified_switcher_to_control == 10
    assert {item.stratum: item.retained_rows for item in record.strata} == {
        "party_at_vote_control": 180,
        "party_at_vote_switcher": 189,
        "party_at_vote_refusal": 97,
    }
    assert record.total_future_topup_rows == 162
