from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from inspect_ai import eval
from inspect_ai.log import read_eval_log

from lab.eval_v2.inspect_task import (
    audit_eval_log,
    deterministic_pairwise_model,
    pairwise_inspect_task,
    pairwise_tools,
)
from lab.eval_v2.pairwise import load_pairwise_audit


def _score_values(sample) -> dict[str, int]:
    score = sample.scores["scientific_components"]
    return dict(score.value)


async def test_real_local_tools_preserve_identity_and_explicit_empty_state() -> None:
    find_people, search_vote_events = pairwise_tools()
    answerable = load_pairwise_audit().rows[0]

    resolved = json.loads(
        await find_people(answerable.candidate.person_a, "118", "house")
    )
    missing = json.loads(await find_people("NX-NOT-PRESENT", "118", "house"))
    votes = json.loads(
        await search_vote_events(answerable.candidate.person_a, "118", "house")
    )

    assert resolved["people"][0]["person_id"] == answerable.candidate.person_a
    assert resolved["state"] == "observed"
    assert missing == {"complete": True, "people": [], "state": "complete_empty"}
    assert votes["state"] == "observed"
    assert votes["complete"] is True
    assert votes["records"]


def test_answerable_and_refusal_run_through_inspect() -> None:
    audit = load_pairwise_audit()
    rows = (audit.rows[0], audit.rows[-1])
    with TemporaryDirectory(prefix=".eval-v2-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                pairwise_inspect_task(rows),
                model=deterministic_pairwise_model(),
                log_dir=log_dir,
                log_format="eval",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )

        assert len(logs) == 1
        log = read_eval_log(logs[0].location)
        assert [_score_values(sample) for sample in log.samples or []] == [
            {"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1},
            {"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1},
        ]
        trace = audit_eval_log(log, [row.candidate.candidate_id for row in rows])
        assert trace.complete


def test_inspect_log_retains_separate_typed_outcomes() -> None:
    row = load_pairwise_audit().rows[0]
    with TemporaryDirectory(prefix=".eval-v2-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                pairwise_inspect_task((row,)),
                model=deterministic_pairwise_model(),
                log_dir=log_dir,
                log_format="json",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )
        log = read_eval_log(logs[0].location)
        score = (log.samples or [])[0].scores["scientific_components"]

        assert score.metadata == {
            "answer_verdict": "pass",
            "evidence_qualification": "pass",
            "corpus_admission": "admit",
            "evidence_state": "observed",
            "owner": "model",
        }
        assert "correct" not in json.loads(
            Path(log.location).read_text(encoding="utf-8")
        )


def test_dataset_reordering_preserves_stable_ids() -> None:
    audit = load_pairwise_audit()
    forward = pairwise_inspect_task(audit.rows[:3]).dataset
    reverse = pairwise_inspect_task(tuple(reversed(audit.rows[:3]))).dataset

    assert {str(sample.id) for sample in forward} == {
        str(sample.id) for sample in reverse
    }


def test_full_frozen_population_runs_through_inspect() -> None:
    audit = load_pairwise_audit()
    with TemporaryDirectory(prefix=".eval-v2-full-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                pairwise_inspect_task(audit.rows),
                model=deterministic_pairwise_model(),
                log_dir=log_dir,
                log_format="eval",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )
        log = read_eval_log(logs[0].location)
        samples = log.samples or []

        assert len(samples) == 48
        assert all(
            _score_values(sample)
            == {"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1}
            for sample in samples
        )
        trace = audit_eval_log(
            log, [row.candidate.candidate_id for row in audit.rows]
        )
        assert trace.complete
