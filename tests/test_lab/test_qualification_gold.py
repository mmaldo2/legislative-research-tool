from __future__ import annotations

import pytest

from lab.qualification.gold_audit import (
    GoldAuditError,
    audit_authoritative_xml_sample,
    audit_pairwise_boundaries,
    audit_pairwise_gold,
    audit_pairwise_methods,
    independent_pairwise_gold,
)
from lab.qualification.source_snapshot import (
    AuthoritativeSampleStratum,
    build_source_snapshot,
    load_source_snapshot,
)
from tests.test_lab.test_qualification_source import _dependencies, _rows


def _snapshot():
    built = build_source_snapshot(_rows(), dependency_digests=_dependencies())
    return load_source_snapshot(built.manifest, built.payload)


def test_independent_gold_folds_frozen_rows_without_sql_or_generator():
    assert independent_pairwise_gold(_snapshot(), "A000001", "B000001") == {
        "agreements": 0,
        "shared_events": 1,
    }


def test_gold_audit_fails_wrong_production_gold_and_missing_authoritative_check():
    snapshot = _snapshot()
    with pytest.raises(GoldAuditError, match="production gold mismatch"):
        audit_pairwise_gold(
            snapshot,
            pairs={"pair-1": ("A000001", "B000001")},
            production_gold={"pair-1": {"agreements": 1, "shared_events": 1}},
            authoritative_checks={"pair-1": {"agreements": 0, "shared_events": 1}},
        )
    with pytest.raises(GoldAuditError, match="authoritative check missing"):
        audit_pairwise_gold(
            snapshot,
            pairs={"pair-1": ("A000001", "B000001")},
            production_gold={"pair-1": {"agreements": 0, "shared_events": 1}},
            authoritative_checks={},
        )


def test_gold_audit_records_exact_source_rows_and_three_methods():
    report = audit_pairwise_gold(
        _snapshot(),
        pairs={"pair-1": ("A000001", "B000001")},
        production_gold={"pair-1": {"agreements": 0, "shared_events": 1}},
        authoritative_checks={"pair-1": {"agreements": 0, "shared_events": 1}},
    )
    item = report.items[0]
    assert item.production == item.independent == item.authoritative
    assert {ref.identity for ref in item.source_rows if ref.table == "vote_records"} == {
        "e1|A000001",
        "e1|B000001",
    }
    assert report.methods == (
        "authoritative_source",
        "production_sql",
        "row_oriented_export",
    )
    assert report.passed is True and report.claim_eligible is False


def _authoritative_snapshot():
    rows = _rows()
    event_id = "us-house-118-2023-0001"
    rows[2]["identity"] = event_id
    rows[2]["values"]["id"] = event_id
    for row in rows:
        if row["table"] == "vote_records":
            row["identity"] = f"{event_id}|{row['values']['person_id']}"
            row["values"]["vote_event_id"] = event_id
    built = build_source_snapshot(rows, dependency_digests=_dependencies())
    return load_source_snapshot(built.manifest, built.payload), event_id


def _xml(vote_b: str = "Nay") -> bytes:
    return (
        "<rollcall-vote><vote-metadata><congress>118</congress>"
        "<rollcall-num>1</rollcall-num><legis-num>H R 1</legis-num>"
        "<action-date>04-Jan-2023</action-date><vote-totals><totals-by-vote>"
        "<yea-total>1</yea-total><nay-total>1</nay-total><present-total>0</present-total>"
        "<not-voting-total>0</not-voting-total></totals-by-vote></vote-totals>"
        "</vote-metadata><vote-data>"
        '<recorded-vote><legislator name-id="A000001"/><vote>Yea</vote></recorded-vote>'
        f'<recorded-vote><legislator name-id="B000001"/><vote>{vote_b}</vote></recorded-vote>'
        "</vote-data></rollcall-vote>"
    ).encode()


def test_authoritative_xml_sample_is_independent_and_fail_closed():
    snapshot, event_id = _authoritative_snapshot()
    report = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event={event_id: _xml()},
        sample_seed=1,
        required_sample_size=1,
        sample_strata=(
            AuthoritativeSampleStratum(
                source="house-clerk", congress="118", chamber="house", year=2023, allocation=1
            ),
        ),
    )
    assert report.passed_available_checks is True
    assert report.qualification_satisfied is True
    assert report.checks[0].compared_casts == 2
    assert {ref.table for ref in report.checks[0].source_rows} == {
        "bills",
        "people",
        "sessions",
        "vote_events",
        "vote_records",
    }

    corrupt = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event={event_id: _xml("Yea")},
        sample_seed=1,
        required_sample_size=1,
        sample_strata=(
            AuthoritativeSampleStratum(
                source="house-clerk", congress="118", chamber="house", year=2023, allocation=1
            ),
        ),
    )
    assert corrupt.passed_available_checks is False
    assert corrupt.qualification_satisfied is False


def test_method_agreement_does_not_claim_source_independence():
    report = audit_pairwise_methods(
        _snapshot(),
        pairs={"pair-1": ("A000001", "B000001")},
        production_gold={"pair-1": {"agreements": 0, "shared_events": 1}},
        historical_gold={"pair-1": {"agreements": 0, "shared_events": 1}},
    )
    assert report.passed is True
    assert report.source_independence == "shared_frozen_ingest"
    assert report.claim_eligible is False
    with pytest.raises(GoldAuditError, match="production gold mismatch"):
        audit_pairwise_methods(
            _snapshot(),
            pairs={"pair-1": ("A000001", "B000001")},
            production_gold={"pair-1": {"agreements": 1, "shared_events": 1}},
            historical_gold={"pair-1": {"agreements": 0, "shared_events": 1}},
        )


def test_authoritative_sample_requires_every_declared_year_stratum():
    snapshot, event_id = _authoritative_snapshot()
    with pytest.raises(GoldAuditError, match="2024"):
        audit_authoritative_xml_sample(
            snapshot,
            xml_by_event={event_id: _xml()},
            sample_seed=1,
            required_sample_size=2,
            sample_strata=(
                AuthoritativeSampleStratum(
                    source="house-clerk",
                    congress="118",
                    chamber="house",
                    year=2023,
                    allocation=1,
                ),
                AuthoritativeSampleStratum(
                    source="house-clerk",
                    congress="118",
                    chamber="house",
                    year=2024,
                    allocation=1,
                ),
            ),
        )


def test_boundary_audit_reports_present_and_missing_classes_without_top_up():
    from lab.qualification.source_snapshot import build_candidate_ledger
    from tests.test_lab.test_qualification_candidates import _spec

    snapshot = _snapshot()
    ledger = build_candidate_ledger(snapshot, _spec(n_ambiguity_twins=0))
    report = audit_pairwise_boundaries(snapshot, ledger)
    assert "zero_agreement_nonzero_shared" in {item.boundary_class for item in report.evidence}
    assert "genuine_entity_ambiguity" in report.missing_classes
    assert report.passed is False and report.claim_eligible is False
