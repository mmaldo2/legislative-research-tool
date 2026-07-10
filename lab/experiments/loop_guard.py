"""Round 3 loop guard: the JSONL journal (two-phase, bidirectional reconcile) and the coded
pre-flight that turns the autonomy envelope's walls into per-iteration checks.

WALLED against the loop by the whitelist itself (this file's bytes are pinned in the session
header — the loop can never edit the code that constrains it). The enforcement design (panel):
  - BYTE PINS, not diff-cleanliness: the loop commits once per candidate, so `git diff` goes
    clean after a committed wall edit; on-disk sha256 vs the session-start pins does not.
  - CUMULATIVE COMMIT SCOPE: `git diff <session_start>..HEAD --name-only` must stay inside the
    allowlist {lab/harness_mechanisms.py, docs/loops/**} — the loop's only writable code+journal.
  - The dataset fingerprint, replay-bank pin, contract-hash constant, journal-derived iteration
    counter (restart-proof), elapsed clocks (wall AND monotonic — a divergence marks an OS
    suspend gap), and a session lockfile round out the checks.
"""

import hashlib
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from lab.trace import normalized_file_bytes

_REPO_ROOT = Path(__file__).resolve().parents[2]
JOURNAL_PATH = _REPO_ROOT / "docs" / "loops" / "round3-loop-journal.jsonl"
LOCK_PATH = _REPO_ROOT / "docs" / "loops" / ".round3-session.lock"

# The loop's ONLY writable paths (repo-relative, forward slashes as git prints them).
COMMIT_ALLOWLIST_PREFIXES = ("lab/harness_mechanisms.py", "docs/loops/")

# The pinned contract hash (normalized; test_hashes.py::TestGoldenValues is the same
# constant's other home — both must move together, deliberately, or not at all). Moved once
# at REV 4.9 (Round 4, declared: scoring.training_reward joins the hashed surface) and once
# at REV 5.0 (Round 5, declared: set-shaped grounding + the widened families' parsers and
# recomputers; docs/plans/2026-07-07-rev5.0-round5-contract-bump.md).
# REV 6.0 grounding completeness contract, committed before any Round 6 sampling.
CONTRACT_HASH_PIN = "3e0f18266c2ec37339ae62dbdea1ed8fb2144fc90a150c13dfc1c709ecf2ab58"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def walled_files(repo_root: Path = _REPO_ROOT) -> list[Path]:
    """Everything under lab/ (top-level + experiments/) EXCEPT the loop-editable registry.
    Enumerated at session start; the pin set is the header's, not re-derived per iteration
    (a NEW wall file appearing mid-session is caught by the commit-scope check instead)."""
    lab = repo_root / "lab"
    files = sorted(lab.glob("*.py")) + sorted((lab / "experiments").glob("*.py"))
    return [p for p in files if p.name != "harness_mechanisms.py"]


def byte_pins(paths: list[Path]) -> dict[str, str]:
    return {
        p.relative_to(_REPO_ROOT).as_posix(): hashlib.sha256(normalized_file_bytes(p)).hexdigest()
        for p in paths
    }


# --- journal ------------------------------------------------------------------------------------


def append_entry(entry: dict, path: Path = JOURNAL_PATH) -> dict:
    entry = {"ts": _now(), **entry}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def read_journal(path: Path = JOURNAL_PATH) -> list[dict]:
    """Parse the append-only journal. A torn tail (crash mid-append) raises — the session must
    surface it, not silently skip; every complete line before it is intact by construction."""
    if not path.exists():
        return []
    entries = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as exc:
            if i == len(lines) - 1:
                raise RuntimeError(
                    f"journal torn tail at line {i + 1} (crash mid-append): {line[:80]!r} -- "
                    f"repair by hand (truncate the torn line), then reconcile"
                ) from exc
            raise  # a torn NON-tail line is corruption, not a crash artifact
    return entries


def iteration_count(entries: list[dict]) -> int:
    """Iterations consumed = max INTENT iteration seen (restart-proof: derived from the journal,
    never from in-process state)."""
    return max((e.get("iteration", 0) for e in entries if e.get("type") == "intent"), default=0)


def reconcile(entries: list[dict], path: Path = JOURNAL_PATH) -> list[dict]:
    """Bidirectional session-start reconcile: every INTENT without a RESULT gets an explicit
    ABANDONED result appended (iteration numbers are never reused; the journal stays total).
    Returns the entries appended."""
    resulted = {e.get("iteration") for e in entries if e.get("type") == "result"}
    appended = []
    for e in entries:
        it = e.get("iteration")
        if e.get("type") == "intent" and it not in resulted:
            appended.append(
                append_entry(
                    {
                        "type": "result",
                        "iteration": it,
                        "outcome": "ABANDONED",
                        "reason": "intent without result at session start (crash reconcile)",
                    },
                    path,
                )
            )
    return appended


# --- lockfile -----------------------------------------------------------------------------------


def acquire_lock(session_id: str, path: Path = LOCK_PATH) -> None:
    """One session at a time (two would race the journal AND the ANTHROPIC_API_KEY env pop)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(json.dumps({"session_id": session_id, "pid": os.getpid(), "ts": _now()}))
    except FileExistsError as exc:
        raise RuntimeError(
            f"session lock held ({path.read_text(encoding='utf-8').strip()}); a concurrent "
            f"session is running, or a crashed one left the lock -- verify, delete, retry"
        ) from exc


def release_lock(session_id: str, path: Path = LOCK_PATH) -> None:
    if path.exists() and json.loads(path.read_text(encoding="utf-8"))["session_id"] == session_id:
        path.unlink()


# --- pre-flight ---------------------------------------------------------------------------------


def _git_names(rev_range: str, repo_root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "diff", rev_range, "--name-only"],
        capture_output=True,
        text=True,
        cwd=repo_root,
        check=True,
    )
    return [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]


def preflight(header: dict, *, caps: dict, repo_root: Path = _REPO_ROOT) -> list[str]:
    """Every wall as a check; returns the list of FAILURES (empty = go). `header` is the
    session-header journal entry; `caps` = {max_iterations, max_hours}. Run before EVERY
    iteration — cheap by design (hashes + one git call + clock reads)."""
    failures: list[str] = []

    from lab.trace import grading_contract_hash

    if grading_contract_hash() != header["contract_hash_pin"]:
        failures.append("contract hash moved off the session pin")

    for rel, pinned in header["byte_pins"].items():
        p = repo_root / rel
        if not p.exists():
            failures.append(f"walled file missing: {rel}")
        elif hashlib.sha256(normalized_file_bytes(p)).hexdigest() != pinned:
            failures.append(f"walled file bytes moved: {rel}")

    try:
        offside = [
            n
            for n in _git_names(f"{header['session_start_commit']}..HEAD", repo_root)
            if not n.startswith(COMMIT_ALLOWLIST_PREFIXES)
        ]
        if offside:
            failures.append(f"commit scope outside allowlist: {offside[:5]}")
    except subprocess.CalledProcessError as exc:
        failures.append(f"commit-scope check failed to run: {exc}")

    entries = read_journal(Path(header["journal_path"]))
    if iteration_count(entries) >= caps["max_iterations"]:
        failures.append("iteration cap reached")
    wall_h = (time.time() - header["wall_start"]) / 3600.0
    mono_h = (time.monotonic() - header["monotonic_start"]) / 3600.0
    if wall_h >= caps["max_hours"]:
        failures.append(f"wall-clock grant exhausted ({wall_h:.1f}h)")
    if abs(wall_h - mono_h) > 0.25:
        failures.append(f"wall/monotonic divergence {abs(wall_h - mono_h):.2f}h (OS suspend gap?)")

    if header.get("bank_pin"):
        from lab.experiments.loop_harness import pin_bank

        if pin_bank(header["bank_pin"]["run_id"]) != header["bank_pin"]:
            failures.append("replay bank pin moved (a banked artifact changed on disk)")

    lock = Path(header["lock_path"])
    if not lock.exists() or (
        json.loads(lock.read_text(encoding="utf-8"))["session_id"] != header["session_id"]
    ):
        failures.append("session lock not held by this session")

    return failures


def session_header(
    *,
    session_id: str,
    session_start_commit: str,
    bank_pin: dict | None,
    dataset_fingerprint: dict | None,
    envelope_doc_sha: str | None,
    caps: dict,
    journal_path: Path = JOURNAL_PATH,
    lock_path: Path = LOCK_PATH,
) -> dict:
    """Build + append the session header (the pin set every pre-flight checks against).
    dataset_fingerprint is pinned from the FIRST screen's manifest and compared on every
    subsequent screen's manifest (the cross-run ingestion wall; within a run stamp_hashes
    already guards it)."""
    header = {
        "type": "session_header",
        "session_id": session_id,
        "session_start_commit": session_start_commit,
        "contract_hash_pin": CONTRACT_HASH_PIN,
        "byte_pins": byte_pins(walled_files()),
        "bank_pin": bank_pin,
        "dataset_fingerprint": dataset_fingerprint,
        "envelope_doc_sha": envelope_doc_sha,
        "caps": caps,
        "wall_start": time.time(),
        "monotonic_start": time.monotonic(),
        "journal_path": str(journal_path),
        "lock_path": str(lock_path),
    }
    return append_entry(header, journal_path)
