"""Minimal local immutable object store used by qualification promotion."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from .canonical import sha256_bytes
from .models import ArtifactRef


class ArtifactCorruptionError(RuntimeError):
    pass


def _durable_replace(source: Path, destination: Path) -> None:
    if os.name == "nt":
        import ctypes

        movefile_replace_existing = 0x1
        movefile_write_through = 0x8
        ok = ctypes.windll.kernel32.MoveFileExW(
            str(source),
            str(destination),
            movefile_replace_existing | movefile_write_through,
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return
    os.replace(source, destination)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    directory_fd = os.open(destination.parent, flags)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(raw_tmp)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        _durable_replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def atomic_write_new(path: Path, payload: bytes) -> None:
    """Publish *payload* atomically without ever replacing existing evidence."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(raw_tmp)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise FileExistsError(f"refusing to overwrite immutable evidence: {path}") from None
        if os.name != "nt":
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            directory_fd = os.open(path.parent, flags)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        if tmp.exists():
            tmp.unlink()


class LocalAuthorityStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, digest: str) -> Path:
        return self.root / "sha256" / digest[:2] / digest

    @staticmethod
    def _read_published(path: Path, timeout_s: float = 1.0) -> bytes:
        """Wait briefly for a concurrent Windows replace/read handle to become visible."""
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                return path.read_bytes()
            except (FileNotFoundError, PermissionError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)

    def put_bytes(self, payload: bytes, *, media_type: str = "application/json") -> ArtifactRef:
        digest = sha256_bytes(payload)
        path = self._path(digest)
        if path.exists():
            existing = self._read_published(path)
            if existing != payload:
                raise ArtifactCorruptionError(f"object {digest} exists with divergent bytes")
        else:
            try:
                atomic_write(path, payload)
            except OSError:
                # Windows may reject os.replace when another publisher won the same digest race.
                # Converge only after verifying the winner byte-for-byte; otherwise propagate.
                try:
                    winner = self._read_published(path)
                except (FileNotFoundError, PermissionError):
                    raise
                if winner != payload:
                    raise
        return ArtifactRef(
            uri=f"cas://sha256/{digest}",
            sha256=digest,
            size_bytes=len(payload),
            media_type=media_type,
        )

    def get_bytes(self, ref: ArtifactRef) -> bytes:
        path = self._path(ref.sha256)
        if not path.exists():
            raise ArtifactCorruptionError(f"missing object {ref.sha256}")
        payload = path.read_bytes()
        if sha256_bytes(payload) != ref.sha256:
            raise ArtifactCorruptionError(f"object {ref.sha256} failed digest verification")
        if ref.size_bytes is not None and len(payload) != ref.size_bytes:
            raise ArtifactCorruptionError(f"object {ref.sha256} failed size verification")
        return payload

    def exists(self, ref: ArtifactRef) -> bool:
        try:
            self.get_bytes(ref)
        except ArtifactCorruptionError:
            return False
        return True
