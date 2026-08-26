from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from inspect_ai import eval
from inspect_ai.log import read_eval_log, write_eval_log

from lab.eval_v2.inspect_task import (
    deterministic_pairwise_model,
    pairwise_inspect_task,
)
from lab.eval_v2.pairwise import load_pairwise_audit
from lab.eval_v2.replay import compare_historical_pairwise


def _run_inspect_log(log_dir: str) -> Path:
    audit = load_pairwise_audit()
    rows = (audit.rows[0], audit.rows[-1])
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
    return Path(logs[0].location)


def _score_payload(path: Path) -> dict[str, dict[str, object]]:
    log = read_eval_log(str(path))
    return {
        str(sample.id): {
            "value": dict(next(iter(sample.scores.values())).value),
            "metadata": dict(next(iter(sample.scores.values())).metadata or {}),
        }
        for sample in log.samples or ()
    }


def test_fresh_process_rescore_makes_no_model_or_tool_call() -> None:
    with TemporaryDirectory(prefix=".eval-v2-replay-", dir=Path.cwd()) as directory:
        trace_path = str(Path.cwd() / ".inspect-test-trace.log")
        environment = {
            "APPDATA": directory,
            "INSPECT_TRACE_FILE": trace_path,
            "LOCALAPPDATA": directory,
            "XDG_DATA_HOME": directory,
        }
        with patch.dict(os.environ, environment):
            source = _run_inspect_log(directory)
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        destination = Path(directory) / "rescored.eval"

        process_environment = os.environ.copy()
        process_environment.update(environment)
        process_environment["INSPECT_DISABLE_MODEL_API"] = "1"
        completed = subprocess.run(
            [
                str(Path(".venv/Scripts/python.exe")),
                "-m",
                "lab.eval_v2.replay",
                "rescore",
                str(source),
                str(destination),
            ],
            cwd=Path.cwd(),
            env=process_environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert completed.returncode == 0, completed.stderr
        assert destination.exists()
        assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
        assert _score_payload(destination) == _score_payload(source)


def test_rescore_ignores_mutated_cached_verdict() -> None:
    with TemporaryDirectory(prefix=".eval-v2-replay-", dir=Path.cwd()) as directory:
        with patch.dict(
            os.environ,
            {
                "APPDATA": directory,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": directory,
                "XDG_DATA_HOME": directory,
            },
        ):
            source = _run_inspect_log(directory)
        log = copy.deepcopy(read_eval_log(str(source)))
        sample = (log.samples or [])[0]
        score = next(iter(sample.scores.values()))
        score.value = {"answer_pass": 0, "evidence_pass": 0, "corpus_admit": 0}
        poisoned = Path(directory) / "poisoned.eval"
        write_eval_log(log, str(poisoned))

        destination = Path(directory) / "corrected.eval"
        environment = os.environ.copy()
        environment.update(
            {
                "APPDATA": directory,
                "INSPECT_DISABLE_MODEL_API": "1",
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": directory,
                "XDG_DATA_HOME": directory,
            }
        )
        completed = subprocess.run(
            [
                str(Path(".venv/Scripts/python.exe")),
                "-m",
                "lab.eval_v2.replay",
                "rescore",
                str(poisoned),
                str(destination),
            ],
            cwd=Path.cwd(),
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert completed.returncode == 0, completed.stderr
        corrected = next(iter(_score_payload(destination).values()))
        assert corrected["value"] == {
            "answer_pass": 1,
            "evidence_pass": 1,
            "corpus_admit": 1,
        }


def test_complete_historical_pairwise_population_decodes_without_mutation() -> None:
    comparison = compare_historical_pairwise()

    assert len(comparison.rows) == 48
    assert len({row.candidate_id for row in comparison.rows}) == 48
    assert {row.position for row in comparison.rows} == set(range(80, 128))
    assert comparison.counts["answer_pass"] >= 47
    assert comparison.counts["legacy_collapsed_correct"] == 10
    assert comparison.counts["answer_vs_legacy_disagreements"] == 37
    assert comparison.counts["admission_vs_legacy_disagreements"] == 37
    assert comparison.counts["alias_resolution_used"] > 0
    assert all(Path(row.raw_path).suffix == ".json" for row in comparison.rows)


def test_historical_report_labels_prospective_differences() -> None:
    comparison = compare_historical_pairwise()
    payload = json.loads(json.dumps(comparison.counts))

    assert payload["population"] == 48
    assert payload["prospective_differences"] > 0
