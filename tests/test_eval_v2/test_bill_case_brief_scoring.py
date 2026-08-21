import ast
from datetime import date
from pathlib import Path

from lab.eval_v2.bill_case_brief import (
    Citation,
    EvidenceIssue,
    EvidenceRecord,
    EvidenceType,
    FindingState,
    HistoricalStage,
    LegislativeCaseBrief,
    ObservationCompleteness,
    ObservationEnvelope,
    ProceduralAssessment,
    ScopeFinding,
    SourceBinding,
    SponsorshipFinding,
    StatusFinding,
    TimelineFinding,
)
from lab.eval_v2.bill_case_brief_gold import (
    RawAction,
    RawAuthorityBill,
    RawSponsorshipEpisode,
    VerdictValue,
    reconstruct_gold,
    score_case_brief,
)


def _source(locator: str) -> SourceBinding:
    return SourceBinding(
        authority="govinfo-billstatus",
        archive_sha256="a" * 64,
        member_path="bill.xml",
        member_sha256="b" * 64,
        locator=locator,
    )


def _records():
    action = EvidenceRecord.create(
        record_type=EvidenceType.ACTION,
        bill_id="bill-1",
        effective_date=date(2023, 1, 3),
        action_order=0,
        payload={"description": "Introduced in House"},
        source=_source("actions/0"),
    )
    sponsor = EvidenceRecord.create(
        record_type=EvidenceType.PRIMARY_SPONSOR,
        bill_id="bill-1",
        effective_date=date(2023, 1, 3),
        payload={
            "person_id": "P0",
            "classification": "primary",
            "episode": 0,
            "is_original_cosponsor": None,
        },
        source=_source("sponsor"),
    )
    return action, sponsor


def _gold():
    action, sponsor = _records()
    raw = RawAuthorityBill(
        jurisdiction_id="us",
        session_id="us-118",
        bill_id="bill-1",
        identifier="HR1",
        introduced_date=date(2023, 1, 3),
        actions=(
            RawAction(
                record_id=action.record_id,
                effective_date=date(2023, 1, 3),
                action_order=0,
                description="Introduced in House",
            ),
        ),
        sponsorships=(
            RawSponsorshipEpisode(
                person_id="P0",
                classification="primary",
                episode=0,
                sponsorship_date=date(2023, 1, 3),
                withdrawal_date=None,
                addition_record_id=sponsor.record_id,
                withdrawal_record_id=None,
            ),
        ),
        votes=(),
    )
    return reconstruct_gold(raw, case_id="case-1", cutoff=date(2023, 1, 3))


def _observations():
    action, sponsor = _records()
    source_digest = "c" * 64
    actions = ObservationEnvelope(
        observation_id="obs-actions",
        tool_name="get_historical_bill_actions",
        case_id="case-1",
        bill_id="bill-1",
        cutoff=date(2023, 1, 3),
        source_digest=source_digest,
        completeness=ObservationCompleteness.COMPLETE,
        records=(action.to_dict(),),
    )
    sponsorship = ObservationEnvelope(
        observation_id="obs-sponsors",
        tool_name="get_historical_bill_sponsorship",
        case_id="case-1",
        bill_id="bill-1",
        cutoff=date(2023, 1, 3),
        source_digest=source_digest,
        completeness=ObservationCompleteness.COMPLETE,
        records=(sponsor.to_dict(),),
    )
    votes = ObservationEnvelope(
        observation_id="obs-votes",
        tool_name="get_historical_bill_roll_calls",
        case_id="case-1",
        bill_id="bill-1",
        cutoff=date(2023, 1, 3),
        source_digest=source_digest,
        completeness=ObservationCompleteness.COMPLETE_EMPTY,
        records=(),
    )
    return actions, sponsorship, votes


def _brief(with_citations: bool = True) -> LegislativeCaseBrief:
    action, sponsor = _records()
    action_citation = (Citation(observation_id="obs-actions", record_ids=(action.record_id,)),)
    sponsor_citation = (Citation(observation_id="obs-sponsors", record_ids=(sponsor.record_id,)),)
    if not with_citations:
        action_citation = sponsor_citation = ()
    return LegislativeCaseBrief(
        scope=ScopeFinding(
            jurisdiction_id="us",
            session_id="us-118",
            bill_id="bill-1",
            identifier="HR1",
            cutoff=date(2023, 1, 3),
            citations=action_citation,
        ),
        status=StatusFinding(
            state=FindingState.SUPPORTED,
            stage=HistoricalStage.INTRODUCED,
            citations=action_citation,
        ),
        timeline=(
            TimelineFinding(
                record_id=action.record_id,
                effective_date=date(2023, 1, 3),
                description="Introduced in House",
                citations=action_citation,
            ),
        ),
        sponsorship=SponsorshipFinding(
            state=FindingState.SUPPORTED,
            primary_sponsor_id="P0",
            active_cosponsor_ids=(),
            citations=sponsor_citation,
        ),
        roll_calls=(),
        evidence_issues=(),
        assessment=ProceduralAssessment(
            next_step="committee consideration or further referral",
            confidence="medium",
            basis_record_ids=(action.record_id,),
            uncertainties=("no linked roll call observed",),
        ),
    )


def _score(brief, **kwargs):
    options = {
        "accounting_available": True,
        "model_calls": 3,
        "max_model_calls": 6,
        "total_tokens": 100,
        "max_total_tokens": 10_000,
        **kwargs,
    }
    return score_case_brief(
        brief,
        _gold(),
        _observations(),
        expected_source_digest="c" * 64,
        **options,
    )


def test_canonical_witness_passes_all_independent_dimensions():
    result = _score(_brief())

    assert {
        result.factual.verdict,
        result.evidence.verdict,
        result.judgment.verdict,
        result.harness.verdict,
        result.resources.verdict,
    } == {VerdictValue.PASS}


def test_correct_facts_without_citations_fail_evidence_only():
    result = _score(_brief(with_citations=False))

    assert result.factual.verdict is VerdictValue.PASS
    assert result.evidence.verdict is VerdictValue.FAIL
    assert result.judgment.verdict is VerdictValue.PASS


def test_complete_empty_observation_supports_an_unavailable_finding():
    brief = _brief().model_copy(
        update={
            "evidence_issues": (
                EvidenceIssue(
                    field="roll_calls",
                    state=FindingState.UNAVAILABLE,
                    description="No bill-linked roll call was observed through cutoff.",
                    citations=(Citation(observation_id="obs-votes", record_ids=()),),
                ),
            )
        }
    )

    result = _score(brief)

    assert result.factual.verdict is VerdictValue.PASS
    assert result.evidence.verdict is VerdictValue.PASS


def test_empty_record_citation_cannot_support_a_positive_fact():
    brief = _brief().model_copy(
        update={
            "scope": _brief().scope.model_copy(
                update={"citations": (Citation(observation_id="obs-actions", record_ids=()),)}
            )
        }
    )

    result = _score(brief)

    assert result.factual.verdict is VerdictValue.PASS
    assert result.evidence.verdict is VerdictValue.FAIL
    assert "empty_record_citation:scope" in result.evidence.reasons


def test_observed_but_unrelated_record_cannot_support_a_timeline_fact():
    sponsor = _records()[1]
    brief = _brief().model_copy(
        update={
            "timeline": (
                _brief()
                .timeline[0]
                .model_copy(
                    update={
                        "citations": (
                            Citation(
                                observation_id="obs-sponsors",
                                record_ids=(sponsor.record_id,),
                            ),
                        )
                    }
                ),
            )
        }
    )

    result = _score(brief)

    assert result.factual.verdict is VerdictValue.PASS
    assert result.evidence.verdict is VerdictValue.FAIL
    assert any(
        reason.startswith("citation_does_not_support:timeline:")
        for reason in result.evidence.reasons
    )


def test_fabricated_contradiction_cannot_pass_evidence_validation():
    action = _records()[0]
    brief = _brief().model_copy(
        update={
            "evidence_issues": (
                EvidenceIssue(
                    field="status",
                    state=FindingState.CONTRADICTORY,
                    description="The record is allegedly contradictory.",
                    citations=(
                        Citation(
                            observation_id="obs-actions",
                            record_ids=(action.record_id,),
                        ),
                    ),
                ),
            )
        }
    )

    result = _score(brief)

    assert result.factual.verdict is VerdictValue.PASS
    assert result.evidence.verdict is VerdictValue.FAIL
    assert "unsupported_evidence_issue:status" in result.evidence.reasons


def test_harness_and_resource_failures_do_not_rewrite_other_verdicts():
    result = _score(
        _brief(),
        harness_errors=("future_record_returned",),
        accounting_available=False,
    )

    assert result.factual.verdict is VerdictValue.PASS
    assert result.evidence.verdict is VerdictValue.PASS
    assert result.harness.verdict is VerdictValue.FAIL
    assert result.resources.verdict is VerdictValue.FAIL


def test_gold_module_has_no_model_facing_derivation_imports():
    path = Path("lab/eval_v2/bill_case_brief_gold.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = {
        "records_at_cutoff",
        "reduce_historical_status",
        "sponsorship_state_at_cutoff",
        "derive_candidate_features",
    }
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    assert forbidden.isdisjoint(imported)
