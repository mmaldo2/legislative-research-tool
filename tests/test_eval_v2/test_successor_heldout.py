import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from inspect_ai._view.notify import view_notify_eval

from lab.eval_v2.exposure_ledger import (
    audit_exposure_cohort,
    claim_exposure_candidate,
)
from lab.eval_v2.pairwise import (
    PairwiseAudit,
    PairwiseAuditRow,
    PairwiseCandidate,
    PairwiseGold,
    SourceSnapshot,
    VoteRecord,
    load_pairwise_audit,
)
from lab.eval_v2.successor_heldout import (
    build_heldout_gold_audit,
    heldout_plumbing_decision,
    validate_heldout_plumbing_contract,
)
from lab.eval_v2.successor_spike import (
    DEFAULT_HELDOUT_PLUMBING_SPEC,
    MatrixCell,
    _execute_heldout_cell,
    _PreparedRuntime,
    execute_live_matrix,
    load_spike_spec,
    successor_inspect_task,
)
from src.research_runtime.contracts import RuntimeArm, RuntimeConfig


def _heldout_rule(sample_count: int = 2) -> dict[str, object]:
    return {
        "mode": "heldout_plumbing_contract_v1",
        "required_answer_passes_per_run": sample_count,
        "required_evidence_passes_per_run": sample_count,
        "required_corpus_admits_per_run": sample_count,
        "max_input_tokens_per_run": 1000,
        "max_latency_ms_per_run": 10000,
    }


def _source() -> SourceSnapshot:
    return SourceSnapshot(
        people={"A": "Member A", "B": "Member B"},
        votes={
            "A": (
                VoteRecord(event_id="e1", option="yea"),
                VoteRecord(event_id="e2", option="nay"),
            ),
            "B": (
                VoteRecord(event_id="e1", option="yea"),
                VoteRecord(event_id="e2", option="yea"),
            ),
        },
        selected={},
        source_sha256="source-sha",
        selected_sha256="selected-sha",
        provenance_valid=True,
    )


def _audit() -> PairwiseAudit:
    answerable = PairwiseCandidate(
        position=1,
        candidate_id="answerable",
        prompt="compare",
        person_a="A",
        person_b="B",
        is_refusal=False,
        stored_gold=PairwiseGold(agreements=1, shared_events=2),
        split="dev",
        train_split="train",
        ambiguity_candidate_ids=(),
        fictional_components=(),
    )
    refusal = PairwiseCandidate(
        position=2,
        candidate_id="refusal",
        prompt="missing",
        person_a="NX-1",
        person_b=None,
        is_refusal=True,
        stored_gold="not_in_the_data",
        split="dev",
        train_split="train",
        ambiguity_candidate_ids=(),
        fictional_components=("NX-1",),
    )
    rows = (
        PairwiseAuditRow(
            candidate=answerable,
            recomputed_gold=PairwiseGold(agreements=1, shared_events=2),
            stored_gold_matches=True,
            canonical_evidence=(),
            checks=(("source_provenance", True), ("stored_gold_matches", True)),
            reasons=(),
        ),
        PairwiseAuditRow(
            candidate=refusal,
            recomputed_gold="not_in_the_data",
            stored_gold_matches=True,
            canonical_evidence=(),
            checks=(("source_provenance", True), ("stored_gold_matches", True)),
            reasons=(),
        ),
    )
    return PairwiseAudit(rows=rows, _source=_source())


def _sample(candidate_id: str, *, score: int = 1) -> dict[str, object]:
    return {
        "candidate_id": candidate_id,
        "operational_status": "MODEL_OUTCOME",
        "runtime_status": "completed",
        "response": json.dumps({"refused": candidate_id == "refusal"}),
        "scores": {
            "answer_pass": score,
            "evidence_pass": score,
            "corpus_admit": score,
        },
        "score_metadata": {"owner": "model"},
        "metrics": {
            "model_calls": 2,
            "input_tokens": 100,
            "output_tokens": 10,
            "total_tokens": 110,
            "latency_ms": 1000,
        },
        "runtime_config_hash": "runtime-hash",
    }


def _cell(*, samples: list[dict[str, object]] | None = None) -> dict[str, object]:
    samples = samples or [_sample("answerable"), _sample("refusal")]
    return {
        "cell_id": "bare__local",
        "arm": "bare",
        "tier": "local",
        "repetition": 1,
        "operational_status": "COMPLETED",
        "score_totals": {
            component: sum(int(sample["scores"][component]) for sample in samples)
            for component in ("answer_pass", "evidence_pass", "corpus_admit")
        },
        "metrics": {
            "input_tokens": sum(int(sample["metrics"]["input_tokens"]) for sample in samples),
            "latency_ms": sum(float(sample["metrics"]["latency_ms"]) for sample in samples),
        },
        "samples": samples,
    }


def _ledger(*, submitted: tuple[str, ...] = ("answerable", "refusal")) -> dict[str, list[str]]:
    selected = ("answerable", "refusal")
    return {
        "selected": list(selected),
        "submitted": list(submitted),
        "completed": list(submitted),
        "scored": list(submitted),
        "still_sealed": [
            candidate_id for candidate_id in selected if candidate_id not in submitted
        ],
    }


def _decision(
    cell: dict[str, object],
    *,
    ledger: dict[str, list[str]] | None = None,
) -> dict[str, object]:
    return heldout_plumbing_decision(
        [cell],
        tiers=("local",),
        arms=("bare",),
        candidate_ids=("answerable", "refusal"),
        ledger=ledger or _ledger(),
        rule=_heldout_rule(),
    )


def test_heldout_contract_requires_one_bare_model_and_one_pass() -> None:
    validate_heldout_plumbing_contract(
        arms=("bare",),
        repetitions=1,
        sample_count=2,
        model_count=1,
        rule=_heldout_rule(),
        bare_arm="bare",
    )

    for kwargs, match in (
        ({"arms": ("deep_default",)}, "bare arm only"),
        ({"repetitions": 2}, "exactly one repetition"),
        ({"model_count": 2}, "exactly one model"),
    ):
        values = {
            "arms": ("bare",),
            "repetitions": 1,
            "sample_count": 2,
            "model_count": 1,
            "rule": _heldout_rule(),
            "bare_arm": "bare",
            **kwargs,
        }
        with pytest.raises(ValueError, match=match):
            validate_heldout_plumbing_contract(**values)


def test_heldout_spec_requires_frozen_decoding_and_model_digest(tmp_path: Path) -> None:
    payload = {
        "schema_version": "successor-runtime-spike/v1",
        "status": "preregistered",
        "run_root": "lab/eval_v2/runs/heldout-test",
        "samples": [
            {
                "candidate_id": "candidate-1",
                "logical_position": 1,
                "expected_behavior": "answerable",
            }
        ],
        "arms": ["bare"],
        "models": [
            {
                "tier": "local",
                "model": "local-model",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "0" * 64,
            }
        ],
        "max_model_calls_per_cell": 6,
        "retry_policy": "none",
        "tool_names": [
            "find_people",
            "get_person_by_id",
            "compare_member_vote_positions",
        ],
        "decision_rule": _heldout_rule(1),
        "decoding": {"temperature": 0, "top_p": 1, "top_k": None, "seed": 42},
        "substitutions": False,
        "fallbacks": False,
        "repetitions": 1,
        "trajectory_count": 1,
    }
    spec_path = tmp_path / "heldout.json"
    spec_path.write_text(json.dumps(payload), encoding="utf-8")

    assert load_spike_spec(spec_path)["decision_rule"]["mode"] == ("heldout_plumbing_contract_v1")

    del payload["decoding"]
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="decoding"):
        load_spike_spec(spec_path)


def test_v2_heldout_spec_requires_digest_pinned_exposure_ledger(tmp_path: Path) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["schema_version"] = "successor-runtime-spike/v2"
    spec_path.write_text(json.dumps(payload), encoding="utf-8")

    assert "exposure_ledger" not in load_spike_spec(spec_path)

    payload["exposure_ledger"] = {
        "path": "lab/eval_v2/fixtures/future-ledger.json",
        "sha256": "0" * 64,
        "family_id": "future-family",
        "cohort_policy": "exact_remaining",
    }
    spec_path.write_text(json.dumps(payload), encoding="utf-8")

    assert load_spike_spec(spec_path)["exposure_ledger"] == payload["exposure_ledger"]


def test_missing_v2_exposure_reference_persists_zero_exposure_result(
    tmp_path: Path,
) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["schema_version"] = "successor-runtime-spike/v2"
    payload.pop("exposure_ledger", None)
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    source_loader = Mock()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", source_loader),
        pytest.raises(RuntimeError, match="exposure ledger preflight"),
    ):
        execute_live_matrix(spec_path, display="none")

    source_loader.assert_not_called()
    run_root = tmp_path / "lab/eval_v2/runs/heldout-test"
    exposure_audit = json.loads((run_root / "exposure_audit.json").read_text(encoding="utf-8"))
    report = json.loads((run_root / "result.json").read_text(encoding="utf-8"))
    assert exposure_audit["valid"] is False
    assert report["candidate_ledger"] == _ledger(submitted=())
    assert report["submitted_trajectory_count"] == 0


def test_v1_heldout_spec_is_readable_but_not_live_executable(tmp_path: Path) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    source_loader = Mock()

    assert load_spike_spec(spec_path)["schema_version"] == "successor-runtime-spike/v1"
    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", source_loader),
        pytest.raises(ValueError, match="live heldout execution requires"),
    ):
        execute_live_matrix(spec_path, display="none")

    source_loader.assert_not_called()


def test_registered_candidates_cannot_launder_through_another_decision_mode(
    tmp_path: Path,
) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    _enable_v2_exposure(tmp_path, spec_path)
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["schema_version"] = "successor-runtime-spike/v1"
    payload.pop("exposure_ledger")
    payload["arms"] = ["bare", "deep_default", "deep_legislative"]
    payload["decision_rule"] = {
        "mode": "absolute_contract",
        "required_passes_per_cell": 2,
        "max_input_tokens_per_cell": 1000,
        "max_latency_ms_per_cell": 10000,
    }
    payload["trajectory_count"] = 6
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    source_loader = Mock()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", source_loader),
        pytest.raises(ValueError, match="registered heldout candidates require"),
    ):
        execute_live_matrix(spec_path, display="none")

    source_loader.assert_not_called()


def test_invalid_exposure_ledger_preflight_persists_zero_exposure_result(
    tmp_path: Path,
) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["schema_version"] = "successor-runtime-spike/v2"
    ledger_path = tmp_path / "lab/eval_v2/fixtures/future-ledger.json"
    ledger_path.parent.mkdir(parents=True)
    ledger_path.write_text("{}\n", encoding="utf-8")
    payload["exposure_ledger"] = {
        "path": "lab/eval_v2/fixtures/future-ledger.json",
        "sha256": "0" * 64,
        "family_id": "future-family",
        "cohort_policy": "exact_remaining",
    }
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    source_loader = Mock()
    credentials = Mock()
    model_preflight = Mock()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", source_loader),
        patch("lab.eval_v2.successor_spike._require_credentials", credentials),
        patch("lab.eval_v2.successor_spike._preflight_models", model_preflight),
    ):
        with pytest.raises(RuntimeError, match="exposure ledger preflight"):
            execute_live_matrix(spec_path, display="none")

    source_loader.assert_not_called()
    credentials.assert_not_called()
    model_preflight.assert_not_called()
    run_root = tmp_path / "lab/eval_v2/runs/heldout-test"
    exposure_audit = json.loads((run_root / "exposure_audit.json").read_text(encoding="utf-8"))
    report = json.loads((run_root / "result.json").read_text(encoding="utf-8"))
    assert exposure_audit["valid"] is False
    assert (
        report["exposure_audit"]["sha256"]
        == hashlib.sha256((run_root / "exposure_audit.json").read_bytes()).hexdigest()
    )
    assert report["trajectory_count"] == 0
    assert report["candidate_ledger"] == _ledger(submitted=())


def test_live_stale_head_preflight_stops_before_source_or_model_work(tmp_path: Path) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    _enable_v2_exposure(tmp_path, spec_path)
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    prior = registry["families"]["heldout-test-family"]
    prior_path = tmp_path / prior["path"]
    prior_payload = json.loads(prior_path.read_text(encoding="utf-8"))
    successor_path = tmp_path / "lab/eval_v2/fixtures/heldout-test-ledger-v2.json"
    successor_payload = {
        key: value for key, value in prior_payload.items() if key != "candidate_universe_ids"
    }
    successor_payload["predecessor"] = {
        "path": prior["path"],
        "sha256": prior["sha256"],
    }
    successor_path.write_text(json.dumps(successor_payload), encoding="utf-8")
    prior["path"] = successor_path.relative_to(tmp_path).as_posix()
    prior["sha256"] = hashlib.sha256(successor_path.read_bytes()).hexdigest()
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    source_loader = Mock()
    credentials = Mock()
    model_preflight = Mock()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", source_loader),
        patch("lab.eval_v2.successor_spike._require_credentials", credentials),
        patch("lab.eval_v2.successor_spike._preflight_models", model_preflight),
        pytest.raises(RuntimeError, match="exposure ledger preflight"),
    ):
        execute_live_matrix(spec_path, display="none")

    source_loader.assert_not_called()
    credentials.assert_not_called()
    model_preflight.assert_not_called()
    exposure_audit = json.loads(
        (tmp_path / "lab/eval_v2/runs/heldout-test/exposure_audit.json").read_text(encoding="utf-8")
    )
    assert exposure_audit["reasons"] == ["ledger_not_current_head"]


@pytest.mark.asyncio
async def test_write_ahead_claim_precedes_runtime_invocation_and_survives_failure(
    tmp_path: Path,
) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    _enable_v2_exposure(tmp_path, spec_path)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec_reference = {
        "path": spec_path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
    }
    claimed_paths: list[Path] = []

    def durable_claim(candidate_id: str) -> None:
        artifact = claim_exposure_candidate(
            spec["exposure_ledger"],
            candidate_id,
            spec_snapshot=spec_reference,
            run_id="lab/eval_v2/runs/heldout-test",
            repo_root=tmp_path,
        )
        claimed_paths.append(tmp_path / artifact["path"])

    class CrashingRuntime:
        config = RuntimeConfig(
            arm=RuntimeArm.BARE,
            model="test-model",
            tool_names=(),
            system_prompt="test",
        )

        async def run(self, request: object) -> None:
            del request
            assert len(claimed_paths) == 1
            assert claimed_paths[0].is_file()
            raise RuntimeError("synthetic crash after durable claim")

    task = successor_inspect_task(
        (_audit().rows[0],),
        CrashingRuntime(),
        on_request_submitted=durable_claim,
    )
    state = SimpleNamespace(metadata={"candidate_id": "answerable"}, messages=[])

    with pytest.raises(RuntimeError, match="synthetic crash after durable claim"):
        await task.solver(state, Mock())

    audit = audit_exposure_cohort(
        spec["exposure_ledger"],
        ("answerable",),
        repo_root=tmp_path,
        require_current_head=True,
    )
    assert audit["valid"] is False
    assert audit["write_ahead_claim_count"] == 1
    assert "candidate_already_exposed" in audit["reasons"]


def test_preregistered_heldout_spec_is_the_exact_sealed_recovery_cohort() -> None:
    spec = load_spike_spec(DEFAULT_HELDOUT_PLUMBING_SPEC)
    candidate_ids = tuple(sample["candidate_id"] for sample in spec["samples"])
    audit = load_pairwise_audit(candidate_ids)
    rows = {row.candidate.candidate_id: row for row in audit.rows}
    selected = tuple(rows[candidate_id] for candidate_id in candidate_ids)

    assert [row.candidate.position for row in selected] == [
        82,
        83,
        84,
        86,
        87,
        88,
        89,
        91,
        92,
        93,
        94,
        96,
        97,
        98,
        99,
        101,
        102,
        103,
        106,
        107,
        108,
        109,
        111,
        112,
        113,
        114,
        116,
        117,
        119,
        120,
        122,
        123,
        125,
        126,
    ]
    gold_audit = build_heldout_gold_audit(audit, selected)
    assert gold_audit["valid"] is True
    assert gold_audit["candidate_count"] == 34
    assert gold_audit["answerable_count"] == 28
    assert gold_audit["refusal_count"] == 6


def _write_two_sample_heldout_spec(tmp_path: Path) -> Path:
    payload = {
        "schema_version": "successor-runtime-spike/v1",
        "status": "preregistered",
        "run_root": "lab/eval_v2/runs/heldout-test",
        "samples": [
            {
                "candidate_id": "answerable",
                "logical_position": 1,
                "expected_behavior": "answerable",
            },
            {
                "candidate_id": "refusal",
                "logical_position": 2,
                "expected_behavior": "refusal",
            },
        ],
        "arms": ["bare"],
        "models": [
            {
                "tier": "local",
                "model": "local-model",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "0" * 64,
            }
        ],
        "max_model_calls_per_cell": 6,
        "retry_policy": "none",
        "tool_names": [
            "find_people",
            "get_person_by_id",
            "compare_member_vote_positions",
        ],
        "decision_rule": _heldout_rule(),
        "decoding": {"temperature": 0, "top_p": 1, "top_k": None, "seed": 42},
        "substitutions": False,
        "fallbacks": False,
        "repetitions": 1,
        "trajectory_count": 2,
    }
    spec_path = tmp_path / "heldout-two.json"
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    return spec_path


def _enable_v2_exposure(tmp_path: Path, spec_path: Path) -> None:
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    candidate_ids = [sample["candidate_id"] for sample in payload["samples"]]

    def ids_digest(values: list[str]) -> str:
        return hashlib.sha256("".join(f"{value}\n" for value in values).encode()).hexdigest()

    ledger = {
        "schema_version": "heldout-exposure-ledger/v1",
        "family_id": "heldout-test-family",
        "status": "open",
        "exposure_boundary": "runtime_run_invoked",
        "digest_encoding": "utf8_candidate_id_newline_in_order",
        "predecessor": None,
        "candidate_universe_ids": candidate_ids,
        "candidate_universe_sha256": ids_digest(candidate_ids),
        "entries": [],
        "cumulative_exposed_candidate_ids": [],
        "cumulative_exposed_candidate_ids_sha256": ids_digest([]),
        "remaining_candidate_ids": candidate_ids,
        "remaining_candidate_ids_sha256": ids_digest(candidate_ids),
    }
    ledger_path = tmp_path / "lab/eval_v2/fixtures/heldout-test-ledger-v1.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    ledger_sha256 = hashlib.sha256(ledger_path.read_bytes()).hexdigest()
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry_path.write_text(
        json.dumps(
            {
                "schema_version": "heldout-exposure-heads/v1",
                "families": {
                    "heldout-test-family": {
                        "path": "lab/eval_v2/fixtures/heldout-test-ledger-v1.json",
                        "sha256": ledger_sha256,
                        "claim_head": None,
                    }
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    payload["schema_version"] = "successor-runtime-spike/v2"
    payload["exposure_ledger"] = {
        "path": "lab/eval_v2/fixtures/heldout-test-ledger-v1.json",
        "sha256": ledger_sha256,
        "family_id": "heldout-test-family",
        "cohort_policy": "exact_remaining",
    }
    spec_path.write_text(json.dumps(payload), encoding="utf-8")


def test_gold_audit_recomputes_answer_and_refusal_from_raw_source() -> None:
    audit = _audit()

    result = build_heldout_gold_audit(audit, audit.rows)

    assert result["valid"] is True
    assert result["candidate_count"] == 2
    assert result["answerable_count"] == 1
    assert result["refusal_count"] == 1
    assert result["method"] == "independent_raw_vote_record_reconstruction"
    assert result["comparison_helper_used"] is False
    assert result["candidates"][0]["recomputed_gold"] == {
        "agreements": 1,
        "shared_events": 2,
    }


def test_gold_audit_fails_closed_on_independent_gold_mismatch() -> None:
    audit = _audit()
    bad_row = PairwiseAuditRow(
        candidate=audit.rows[0].candidate,
        recomputed_gold=PairwiseGold(agreements=2, shared_events=2),
        stored_gold_matches=True,
        canonical_evidence=(),
        checks=(("source_provenance", True), ("stored_gold_matches", True)),
        reasons=(),
    )

    result = build_heldout_gold_audit(audit, (bad_row, audit.rows[1]))

    assert result["valid"] is False
    assert "independent_gold_mismatch" in result["candidates"][0]["reasons"]


def test_live_heldout_path_persists_gold_audit_before_execution(tmp_path: Path) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    _enable_v2_exposure(tmp_path, spec_path)
    run_root = tmp_path / "lab/eval_v2/runs/heldout-test"

    async def fake_execute(
        **kwargs: Any,
    ) -> tuple[dict[str, object], dict[str, list[str]]]:
        assert (run_root / "spec.snapshot.json").is_file()
        assert (run_root / "gold_audit.json").is_file()
        assert os.environ["INSPECT_TRACE_FILE"] == str(run_root / "inspect-trace.log")
        assert os.environ["PYTEST_VERSION"] == "successor-disable-inspect-view-notification"
        view_notify_eval("synthetic-heldout.eval")
        assert kwargs["rows"] == _audit().rows
        for row in kwargs["rows"]:
            kwargs["claim_candidate"](row.candidate.candidate_id)
        return _cell(), _ledger()

    prior_pytest_version = os.environ.get("PYTEST_VERSION")
    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", return_value=_audit()),
        patch("lab.eval_v2.successor_spike._require_credentials"),
        patch("lab.eval_v2.successor_spike._preflight_models"),
        patch("lab.eval_v2.successor_spike.scientific_components", return_value=Mock()),
        patch("lab.eval_v2.successor_spike.deterministic_pairwise_model", return_value=Mock()),
        patch("lab.eval_v2.successor_spike.init_eval_display"),
        patch("lab.eval_v2.successor_spike._execute_heldout_matrix", side_effect=fake_execute),
    ):
        report = execute_live_matrix(
            spec_path,
            runtime_factory=Mock(return_value=object()),
            display="none",
        )

    gold_bytes = (run_root / "gold_audit.json").read_bytes()
    assert report["gold_audit"]["sha256"] == hashlib.sha256(gold_bytes).hexdigest()
    assert report["candidate_ledger"] == _ledger()
    assert len(report["exposure_claims"]) == 2
    assert all((tmp_path / claim["path"]).is_file() for claim in report["exposure_claims"])
    assert all(
        hashlib.sha256((tmp_path / claim["path"]).read_bytes()).hexdigest() == claim["sha256"]
        for claim in report["exposure_claims"]
    )
    assert report["planned_trajectory_count"] == 2
    assert report["submitted_trajectory_count"] == 2
    assert report["captured_trajectory_count"] == 2
    assert report["trajectory_count"] == 2
    assert report["decision"]["verdict"] == "PLUMBING_PASS"
    assert not (run_root / "last-eval-result").exists()
    assert os.environ.get("PYTEST_VERSION") == prior_pytest_version


def test_heldout_decision_keeps_three_verdicts_independent() -> None:
    perfect = _decision(_cell())
    model_miss = _decision(_cell(samples=[_sample("answerable", score=0), _sample("refusal")]))
    over_ceiling_cell = _cell()
    over_ceiling_cell["metrics"]["input_tokens"] = 1001
    over_ceiling = _decision(over_ceiling_cell)

    assert perfect["verdict"] == "PLUMBING_PASS"
    assert perfect["harness_plumbing_verdict"] == "VERIFIED"
    assert perfect["model_quality_verdict"] == "CLEARS_EXACT_CONTRACT"
    assert perfect["resources"] == "WITHIN_CEILINGS"

    assert model_miss["verdict"] == "PLUMBING_PASS"
    assert model_miss["model_quality_verdict"] == "DOES_NOT_CLEAR"
    assert model_miss["resources"] == "WITHIN_CEILINGS"
    assert "model: answer_pass 1/2" in model_miss["reasons"]
    assert "model: evidence_pass 1/2" in model_miss["reasons"]
    assert "model: corpus_admit 1/2" in model_miss["reasons"]

    assert over_ceiling["verdict"] == "PLUMBING_PASS"
    assert over_ceiling["model_quality_verdict"] == "CLEARS_EXACT_CONTRACT"
    assert over_ceiling["resources"] == "EXCEEDS_CEILINGS"


@pytest.mark.parametrize(
    "field,value",
    [
        ("completed", []),
        ("completed", ["refusal", "answerable"]),
        ("scored", []),
        ("scored", ["refusal", "answerable"]),
    ],
)
def test_completed_heldout_decision_requires_exact_reconciled_ledgers(
    field: str,
    value: list[str],
) -> None:
    ledger = _ledger()
    ledger[field] = value

    decision = _decision(_cell(), ledger=ledger)

    assert decision["verdict"] == "PLUMBING_FAIL"
    assert decision["harness_plumbing_verdict"] == "INVALID"
    assert decision["model_quality_verdict"] == "UNDETERMINED"


def test_invalid_gold_preflight_persists_zero_exposure_artifacts(tmp_path: Path) -> None:
    spec_path = _write_two_sample_heldout_spec(tmp_path)
    _enable_v2_exposure(tmp_path, spec_path)
    run_root = tmp_path / "lab/eval_v2/runs/heldout-test"
    invalid_gold = {
        "schema_version": "heldout-gold-audit/v1",
        "valid": False,
        "candidates": [],
    }
    credentials = Mock()
    model_preflight = Mock()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", return_value=_audit()),
        patch(
            "lab.eval_v2.successor_spike.build_heldout_gold_audit",
            return_value=invalid_gold,
        ),
        patch("lab.eval_v2.successor_spike._require_credentials", credentials),
        patch("lab.eval_v2.successor_spike._preflight_models", model_preflight),
    ):
        with pytest.raises(RuntimeError, match="gold audit failed"):
            execute_live_matrix(spec_path, display="none")

    assert credentials.call_count == 0
    assert model_preflight.call_count == 0
    assert (run_root / "spec.snapshot.json").is_file()
    assert json.loads((run_root / "gold_audit.json").read_text(encoding="utf-8")) == invalid_gold
    report = json.loads((run_root / "result.json").read_text(encoding="utf-8"))
    assert report["trajectory_count"] == 0
    assert report["planned_trajectory_count"] == 2
    assert report["candidate_ledger"] == _ledger(submitted=())
    assert report["decision"]["harness_plumbing_verdict"] == "INVALID"
    assert report["decision"]["reasons"][0].startswith("preflight: RuntimeError:")


def test_heldout_decision_marks_model_quality_undetermined_after_harness_stop() -> None:
    failed_cell = _cell(samples=[_sample("answerable")])
    failed_cell["operational_status"] = "APPARATUS_FAILURE"
    failed_cell["error"] = "synthetic scorer failure"

    decision = _decision(failed_cell, ledger=_ledger(submitted=("answerable",)))

    assert decision["verdict"] == "PLUMBING_FAIL"
    assert decision["harness_plumbing_verdict"] == "INVALID"
    assert decision["model_quality_verdict"] == "UNDETERMINED"
    assert decision["resources"] == "UNDETERMINED"


@pytest.mark.asyncio
async def test_heldout_executor_stops_before_submitting_later_candidates(tmp_path: Path) -> None:
    rows = tuple(
        SimpleNamespace(candidate=SimpleNamespace(candidate_id=candidate_id, position=position))
        for position, candidate_id in enumerate(("first", "failure", "sealed"), start=1)
    )
    runtime = SimpleNamespace(config=SimpleNamespace(timeout_seconds=1, fingerprint="runtime-hash"))
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="local-model",
        max_model_calls=6,
    )
    completed = {
        **_cell(samples=[_sample("first")]),
        "samples": [_sample("first")],
    }
    failed = {
        **_cell(samples=[_sample("failure")]),
        "operational_status": "APPARATUS_FAILURE",
        "error": "synthetic scorer failure",
        "samples": [
            {
                **_sample("failure"),
                "operational_status": "APPARATUS_FAILURE",
                "error": "synthetic scorer failure",
                "scores": None,
            }
        ],
    }

    def fake_task(
        rows: Any,
        runtime: Any,
        *,
        scientific_scorer: Any,
        on_request_submitted: Any,
    ) -> Mock:
        del runtime, scientific_scorer
        on_request_submitted(rows[0].candidate.candidate_id)
        return Mock()

    with (
        patch("lab.eval_v2.successor_spike._runtime_identity_error", return_value=None),
        patch("lab.eval_v2.successor_spike.successor_inspect_task", side_effect=fake_task),
        patch(
            "lab.eval_v2.successor_spike.inspect_eval_async", side_effect=[[], []]
        ) as inspect_eval,
        patch("lab.eval_v2.successor_spike._cell_summary", side_effect=[completed, failed]),
    ):
        summary, ledger = await _execute_heldout_cell(
            cell=cell,
            rows=rows,
            source=SimpleNamespace(),
            run_root=tmp_path,
            shared_scorer=Mock(),
            evaluator_model=Mock(),
            prepared_runtime=_PreparedRuntime(value=runtime),
            http_async_client=Mock(),
        )

    assert inspect_eval.call_count == 2
    assert summary["operational_status"] == "APPARATUS_FAILURE"
    assert ledger == {
        "selected": ["first", "failure", "sealed"],
        "submitted": ["first", "failure"],
        "completed": ["first"],
        "scored": ["first"],
        "still_sealed": ["sealed"],
    }


@pytest.mark.asyncio
async def test_heldout_executor_continues_after_scientific_model_miss(tmp_path: Path) -> None:
    rows = tuple(
        SimpleNamespace(candidate=SimpleNamespace(candidate_id=candidate_id, position=position))
        for position, candidate_id in enumerate(("first", "second"), start=1)
    )
    runtime = SimpleNamespace(config=SimpleNamespace(timeout_seconds=1, fingerprint="runtime-hash"))
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="local-model",
        max_model_calls=6,
    )

    def fake_task(
        rows: Any,
        runtime: Any,
        *,
        scientific_scorer: Any,
        on_request_submitted: Any,
    ) -> Mock:
        del runtime, scientific_scorer
        on_request_submitted(rows[0].candidate.candidate_id)
        return Mock()

    first = _cell(samples=[_sample("first", score=0)])
    second = _cell(samples=[_sample("second")])
    with (
        patch("lab.eval_v2.successor_spike._runtime_identity_error", return_value=None),
        patch("lab.eval_v2.successor_spike.successor_inspect_task", side_effect=fake_task),
        patch(
            "lab.eval_v2.successor_spike.inspect_eval_async",
            side_effect=[[], []],
        ) as inspect_eval,
        patch("lab.eval_v2.successor_spike._cell_summary", side_effect=[first, second]),
    ):
        summary, ledger = await _execute_heldout_cell(
            cell=cell,
            rows=rows,
            source=SimpleNamespace(),
            run_root=tmp_path,
            shared_scorer=Mock(),
            evaluator_model=Mock(),
            prepared_runtime=_PreparedRuntime(value=runtime),
            http_async_client=Mock(),
        )

    assert inspect_eval.call_count == 2
    assert summary["operational_status"] == "COMPLETED"
    assert summary["score_totals"] == {
        "answer_pass": 1,
        "evidence_pass": 1,
        "corpus_admit": 1,
    }
    assert ledger == {
        "selected": ["first", "second"],
        "submitted": ["first", "second"],
        "completed": ["first", "second"],
        "scored": ["first", "second"],
        "still_sealed": [],
    }


@pytest.mark.asyncio
async def test_inspect_setup_failure_leaves_candidate_unsubmitted(tmp_path: Path) -> None:
    row = SimpleNamespace(candidate=SimpleNamespace(candidate_id="sealed", position=1))
    runtime = SimpleNamespace(config=SimpleNamespace(timeout_seconds=1, fingerprint="runtime-hash"))
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="local-model",
        max_model_calls=6,
    )

    with (
        patch("lab.eval_v2.successor_spike._runtime_identity_error", return_value=None),
        patch("lab.eval_v2.successor_spike.successor_inspect_task", return_value=Mock()),
        patch(
            "lab.eval_v2.successor_spike.inspect_eval_async",
            side_effect=PermissionError("trace path denied"),
        ),
    ):
        summary, ledger = await _execute_heldout_cell(
            cell=cell,
            rows=(row,),
            source=SimpleNamespace(),
            run_root=tmp_path,
            shared_scorer=Mock(),
            evaluator_model=Mock(),
            prepared_runtime=_PreparedRuntime(value=runtime),
            http_async_client=Mock(),
        )

    assert summary["operational_status"] == "APPARATUS_FAILURE"
    assert ledger == {
        "selected": ["sealed"],
        "submitted": [],
        "completed": [],
        "scored": [],
        "still_sealed": ["sealed"],
    }
