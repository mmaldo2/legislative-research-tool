"""Proof-first contract tests for the local qualification authority store."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from lab.qualification.models import ArtifactRef
from lab.qualification.store import (
    ArtifactCorruptionError,
    LocalAuthorityStore,
    atomic_write,
)


def _object_path(root: Path, ref: ArtifactRef) -> Path:
    matches = list(root.rglob(ref.sha256))
    assert len(matches) == 1, f"expected one object for {ref.sha256}, found {matches}"
    return matches[0]


def _temp_files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.tmp"))


def test_put_get_exists_and_identical_deduplication(tmp_path):
    store = LocalAuthorityStore(tmp_path)
    payload = b'{"record":"same bytes"}'

    first = store.put_bytes(payload, media_type="application/json")
    object_path = _object_path(tmp_path, first)
    stat_before = object_path.stat()
    second = store.put_bytes(payload, media_type="application/json")

    assert second == first
    assert object_path.stat().st_ino == stat_before.st_ino
    assert store.exists(first)
    assert store.get_bytes(first) == payload
    assert _temp_files(tmp_path) == []


def test_one_byte_difference_has_a_different_identity(tmp_path):
    store = LocalAuthorityStore(tmp_path)

    left = store.put_bytes(b"authority-v1")
    right = store.put_bytes(b"authority-v2")

    assert left.sha256 != right.sha256
    assert left.uri != right.uri
    assert store.get_bytes(left) == b"authority-v1"
    assert store.get_bytes(right) == b"authority-v2"


def test_put_rejects_corrupted_existing_object(tmp_path):
    store = LocalAuthorityStore(tmp_path)
    payload = b"immutable authority object"
    ref = store.put_bytes(payload)
    _object_path(tmp_path, ref).write_bytes(b"corrupt authority object")

    with pytest.raises(ArtifactCorruptionError, match="divergent bytes"):
        store.put_bytes(payload)

    assert not store.exists(ref)
    with pytest.raises(ArtifactCorruptionError, match="digest verification"):
        store.get_bytes(ref)


@pytest.mark.parametrize("failure_point", ["fsync", "replace"])
def test_atomic_write_failure_leaves_prior_destination_intact(tmp_path, monkeypatch, failure_point):
    destination = tmp_path / "authority" / "head.json"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"previous committed bytes")

    def fail(*_args, **_kwargs):
        raise OSError(f"injected {failure_point} failure")

    target = (
        "lab.qualification.store._durable_replace"
        if failure_point == "replace"
        else "lab.qualification.store.os.fsync"
    )
    monkeypatch.setattr(target, fail)

    with pytest.raises(OSError, match=f"injected {failure_point} failure"):
        atomic_write(destination, b"uncommitted replacement")

    assert destination.read_bytes() == b"previous committed bytes"
    assert _temp_files(tmp_path) == []


def test_atomic_write_success_replaces_destination_without_temp_leftovers(tmp_path):
    destination = tmp_path / "authority" / "head.json"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"old")

    atomic_write(destination, b"new")

    assert destination.read_bytes() == b"new"
    assert _temp_files(tmp_path) == []


def test_concurrent_identical_puts_converge_on_one_object(tmp_path):
    store = LocalAuthorityStore(tmp_path)
    payload = b"one immutable object from concurrent publishers"
    workers = 8
    barrier = Barrier(workers)

    def put() -> ArtifactRef:
        barrier.wait()
        return store.put_bytes(payload)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        refs = list(executor.map(lambda _index: put(), range(workers)))

    assert len({ref.sha256 for ref in refs}) == 1
    assert all(ref == refs[0] for ref in refs)
    assert store.get_bytes(refs[0]) == payload
    assert len(list(tmp_path.rglob(refs[0].sha256))) == 1
    assert _temp_files(tmp_path) == []


def test_missing_object_fails_get_and_returns_false_from_exists(tmp_path):
    store = LocalAuthorityStore(tmp_path)
    ref = ArtifactRef(
        uri="cas://sha256/" + "a" * 64,
        sha256="a" * 64,
        size_bytes=1,
    )

    assert not store.exists(ref)
    with pytest.raises(ArtifactCorruptionError, match="missing object"):
        store.get_bytes(ref)


def test_wrong_declared_size_is_rejected(tmp_path):
    store = LocalAuthorityStore(tmp_path)
    ref = store.put_bytes(b"sized payload")
    wrong_size = ref.model_copy(update={"size_bytes": ref.size_bytes + 1})

    assert not store.exists(wrong_size)
    with pytest.raises(ArtifactCorruptionError, match="size verification"):
        store.get_bytes(wrong_size)


def test_wrong_digest_is_rejected(tmp_path):
    store = LocalAuthorityStore(tmp_path)
    ref = store.put_bytes(b"digest-bound payload")
    _object_path(tmp_path, ref).write_bytes(b"same path, wrong digest")

    assert not store.exists(ref)
    with pytest.raises(ArtifactCorruptionError, match="digest verification"):
        store.get_bytes(ref)
