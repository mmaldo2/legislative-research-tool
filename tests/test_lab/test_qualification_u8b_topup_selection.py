from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from lab.qualification import u8b_topup_selection as topup
from lab.qualification.canonical import canonical_json_bytes, validate_canonical_bytes
from lab.qualification.u8b_selection_algorithm import ExposureIndex, SelectionCandidate

REPO = Path(__file__).resolve().parents[2]


def _candidate(
    candidate_id: str,
    *,
    stratum: str = "s",
    member: str = "P000001",
    prompt: str | None = None,
) -> SelectionCandidate:
    return SelectionCandidate(
        candidate_id=candidate_id,
        stratum=stratum,
        template_id="lift.member_summary_118house",
        params={"person_id": member, "congress": "118", "chamber": "house"},
        prompt=prompt or f"prompt {candidate_id}",
        gold={"yea": 1, "nay": 1, "other": 0},
        grader="fields",
        is_refusal=False,
        refusal_reason=None,
        supervised_target_member_ids=(member,),
        semantic_entity_tuple=("member_summary", "118", "house", member),
        determining_evidence_sha256="1" * 64,
    )


def _decision(candidate: SelectionCandidate, *, eligible: bool = True) -> topup.TopupDecision:
    return topup.TopupDecision(
        candidate=candidate,
        eligible=eligible,
        prior_exposure_reasons=() if eligible else ("candidate_id_overlap",),
        prior_audit_overlaps=(),
        selection_overlap_reasons=(),
        selection_audit_overlaps=(),
    )


def test_self_distill_policy_binds_exact_round5_decoding_and_context() -> None:
    policies = {item.template_id: item for item in topup._policy_contracts()}
    party = policies[topup.TEMPLATE_LIFT_PARTY]

    assert party.context_limit == 65_536
    assert party.max_new_tokens == 2_048
    assert party.temperature == 0.7
    assert party.top_p == 0.95
    assert party.max_turns == 20
    assert party.timeout_seconds == 600


def test_committed_authority_is_canonical_zero_cost_and_postdates_implementation() -> None:
    stored = REPO / topup.AUTHORITY_PATH
    record = validate_canonical_bytes(stored.read_bytes(), topup.TopupSelectionAuthority)

    assert stored.read_bytes() == canonical_json_bytes(record)
    assert record.status == "FROZEN/NO_IDENTITIES/NO_EXTERNAL_CALLS"
    assert record.identities_materialized is False
    assert record.observed_support_counts_recorded is False
    assert record.provider_calls == record.model_calls == record.training_calls == 0
    assert record.actual_cost_usd == "0.00"
    assert record.final_training_corpus_rows == 1160
    assert len(record.implementation_closure.dependencies) > 300
    topup._authenticate_implementation_closure(REPO, record.implementation_closure)
    assert topup._authority_commit(REPO, record)


def test_prior_member_reuse_is_removed_without_removing_exact_vetoes(
    tmp_path: Path, monkeypatch
) -> None:
    original = ExposureIndex(
        training_target_members={"P000001"},
        historical_member_mentions={"P000001"},
        candidate_ids={"duplicate"},
        task_specific_target_event_ids={"event-1"},
    )
    monkeypatch.setattr(topup, "_build_exposure_index", lambda _repo: (original, {}))
    corpus = tmp_path / "final.jsonl"
    corpus.write_text(
        json.dumps(
            {
                "instance_id": "final-row",
                "template_id": "lift.party_at_vote",
                "params": {
                    "person_id": "P000002",
                    "vote_event_id": "event-final",
                    "kind": "control",
                },
                "prompt": "final prompt",
                "gold": ["D"],
                "is_refusal": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(topup, "FINAL_TRAINING_CORPUS_PATH", corpus.name)

    result, metadata = topup._prior_index_without_member_veto(tmp_path)

    assert result.training_target_members == set()
    assert result.historical_member_mentions == {"P000001", "P000002"}
    assert result.candidate_ids == {"duplicate", "final-row"}
    assert "event-1" in result.task_specific_target_event_ids
    assert metadata["final_training_corpus"]["row_count"] == 1


def test_selected_member_declaration_is_independently_rederived(
    tmp_path: Path, monkeypatch
) -> None:
    bad = _candidate("bad-member-declaration").model_copy(
        update={"supervised_target_member_ids": ()}
    )
    archive_path = tmp_path / "selected.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("selected_cases.jsonl", bad.model_dump_json() + "\n")
    monkeypatch.setattr(topup, "V3_ARCHIVE_PATH", archive_path.name)
    monkeypatch.setattr(topup, "load_fully_verified_v3", lambda _repo: object())

    with pytest.raises(ValueError, match="supervised member declaration differs"):
        topup._selected_index(tmp_path)


def test_hash_min_topup_selection_is_order_invariant(monkeypatch) -> None:
    monkeypatch.setattr(topup, "TARGETS", (("s1", 2), ("s2", 1)))
    decisions = [
        _decision(_candidate("a", stratum="s1")),
        _decision(_candidate("b", stratum="s1")),
        _decision(_candidate("c", stratum="s1")),
        _decision(_candidate("d", stratum="s2")),
        _decision(_candidate("blocked", stratum="s2"), eligible=False),
    ]

    first = topup.select_topups(decisions)
    second = topup.select_topups(list(reversed(decisions)))

    assert first == second
    assert [item.stratum for item in first] == ["s1", "s1", "s2"]


def test_support_requests_are_the_executable_source_of_truth(monkeypatch) -> None:
    calls: list[tuple[str, int]] = []

    def generator(name):
        def run(_conn, requested, _seed, _precomputed, **_kwargs):
            calls.append((name, requested))
            return []

        return run

    monkeypatch.setattr(topup, "SUPPORT_REQUESTS", (("lift_covoting", 7), ("lift_pairwise2", 9)))
    monkeypatch.setattr(topup, "generate_lift_covoting", generator("lift_covoting"))
    monkeypatch.setattr(topup, "generate_lift_pairwise2", generator("lift_pairwise2"))
    monkeypatch.setattr(topup, "generate_lift_party_at_vote", generator("lift_party_at_vote"))

    assert topup._support(object(), "0" * 64) == []
    assert calls == [("lift_covoting", 7), ("lift_pairwise2", 9)]


def test_insufficient_eligible_support_is_a_hard_stop(monkeypatch) -> None:
    monkeypatch.setattr(topup, "TARGETS", (("s", 2),))

    with pytest.raises(ValueError, match="insufficient eligible top-up support"):
        topup.select_topups([_decision(_candidate("only"))])


def test_one_shot_builder_refuses_overwrite_before_materialization(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "freeze.json").write_text("occupied", encoding="utf-8")
    monkeypatch.setattr(topup, "FREEZE_PATH", "freeze.json")
    monkeypatch.setattr(topup, "ARCHIVE_PATH", "freeze.zip")
    monkeypatch.setattr(
        topup,
        "_materialize",
        lambda _repo: pytest.fail("materialization must not run after overwrite refusal"),
    )

    with pytest.raises(ValueError, match="one-shot build refuses overwrite"):
        topup.build_freeze(tmp_path)


def test_archive_publication_is_atomic_and_deterministic(tmp_path: Path, monkeypatch) -> None:
    captured: list[tuple[Path, bytes]] = []
    monkeypatch.setattr(topup, "ARCHIVE_MEMBERS", ("a.json", "b.json"))
    monkeypatch.setattr(
        topup, "atomic_write", lambda path, payload: captured.append((path, payload))
    )
    destination = tmp_path / "freeze.zip"

    topup._write_archive(destination, {"a.json": b"a", "b.json": b"b"})

    assert not destination.exists()
    assert captured[0][0] == destination
    with zipfile.ZipFile(io.BytesIO(captured[0][1])) as archive:
        assert archive.namelist() == ["a.json", "b.json"]
        assert archive.read("a.json") == b"a"
