"""Round 3 loop guard: JSONL journal (two-phase, torn-tail, bidirectional reconcile), the
session lock, and the coded pre-flight walls. Hermetic (tmp_path journals/locks; the pre-flight
runs against the real repo read-only)."""

import json

import pytest

from lab.experiments import loop_guard as lg


def test_append_read_roundtrip_and_iteration_count(tmp_path):
    j = tmp_path / "j.jsonl"
    lg.append_entry({"type": "intent", "iteration": 1, "candidate": "x"}, j)
    lg.append_entry({"type": "result", "iteration": 1, "outcome": "tier0_no_go"}, j)
    lg.append_entry({"type": "intent", "iteration": 2, "candidate": "y"}, j)
    entries = lg.read_journal(j)
    assert [e["type"] for e in entries] == ["intent", "result", "intent"]
    assert all("ts" in e for e in entries)
    assert lg.iteration_count(entries) == 2


def test_torn_tail_raises_with_repair_guidance(tmp_path):
    j = tmp_path / "j.jsonl"
    lg.append_entry({"type": "intent", "iteration": 1}, j)
    with open(j, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"type": "result", "iter')  # crash mid-append
    with pytest.raises(RuntimeError, match="torn tail"):
        lg.read_journal(j)


def test_reconcile_abandons_unresulted_intents_only(tmp_path):
    j = tmp_path / "j.jsonl"
    lg.append_entry({"type": "intent", "iteration": 1}, j)
    lg.append_entry({"type": "result", "iteration": 1, "outcome": "promoted"}, j)
    lg.append_entry({"type": "intent", "iteration": 2}, j)  # crashed before any evaluation
    appended = lg.reconcile(lg.read_journal(j), j)
    assert len(appended) == 1 and appended[0]["iteration"] == 2
    assert appended[0]["outcome"] == "ABANDONED"
    # idempotent: a second reconcile appends nothing (iteration 2 now has a result)
    assert lg.reconcile(lg.read_journal(j), j) == []


def test_lock_is_exclusive_and_owner_released(tmp_path):
    lock = tmp_path / ".lock"
    lg.acquire_lock("s1", lock)
    with pytest.raises(RuntimeError, match="session lock held"):
        lg.acquire_lock("s2", lock)
    lg.release_lock("s2", lock)  # non-owner: no-op
    assert lock.exists()
    lg.release_lock("s1", lock)
    assert not lock.exists()


def _header(tmp_path, **caps):
    j = tmp_path / "j.jsonl"
    lock = tmp_path / ".lock"
    lg.acquire_lock("s1", lock)
    return lg.session_header(
        session_id="s1",
        session_start_commit="HEAD",
        bank_pin=None,
        dataset_fingerprint=None,
        envelope_doc_sha=None,
        caps={"max_iterations": 12, "max_hours": 10, **caps},
        journal_path=j,
        lock_path=lock,
    )


def test_preflight_green_on_a_clean_session(tmp_path):
    header = _header(tmp_path)
    failures = lg.preflight(header, caps=header["caps"])
    assert failures == []


def test_preflight_catches_byte_pin_and_iteration_and_lock_walls(tmp_path):
    header = _header(tmp_path)
    # a walled file's pinned bytes "moved" (tamper the pin — equivalent to editing the file)
    victim = next(iter(header["byte_pins"]))
    header["byte_pins"][victim] = "0" * 64
    # iteration cap consumed
    lg.append_entry({"type": "intent", "iteration": 12}, tmp_path / "j.jsonl")
    # lock lost
    (tmp_path / ".lock").write_text(json.dumps({"session_id": "intruder"}), encoding="utf-8")
    failures = lg.preflight(header, caps=header["caps"])
    assert any("bytes moved" in f for f in failures)
    assert any("iteration cap" in f for f in failures)
    assert any("lock" in f for f in failures)


def test_preflight_catches_contract_pin_drift(tmp_path, monkeypatch):
    header = _header(tmp_path)
    header["contract_hash_pin"] = "not-the-contract"
    failures = lg.preflight(header, caps=header["caps"])
    assert any("contract hash moved" in f for f in failures)


def test_walled_files_exclude_only_the_registry():
    names = {p.name for p in lg.walled_files()}
    assert "harness_mechanisms.py" not in names
    for must in (
        "harness_frame.py",
        "solvers.py",
        "grounding.py",
        "loop_guard.py",
        "loop_harness.py",
    ):
        assert must in names
