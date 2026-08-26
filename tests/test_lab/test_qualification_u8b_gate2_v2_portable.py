import io
import subprocess
import zipfile
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_gate2_v2_execution import build_primary_execution_proposal
from lab.qualification.u8b_gate2_v2_protocol import build_gate2_v2_protocol
from lab.qualification.u8b_gate2_v2_selection import (
    build_gate2_v2_identity_freeze,
    build_gate2_v2_selection,
    verify_gate2_v2_identity_freeze,
)

REPO = Path(__file__).resolve().parents[2]


def _head(repo) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_protocol_selection_and_portable_freeze_rebuild_exactly() -> None:
    protocol_a = build_gate2_v2_protocol(REPO)
    protocol_b = build_gate2_v2_protocol(REPO)
    selection_a = build_gate2_v2_selection(REPO)
    selection_b = build_gate2_v2_selection(REPO)
    freeze_a = build_gate2_v2_identity_freeze(REPO)
    freeze_b = build_gate2_v2_identity_freeze(REPO)

    assert canonical_json_bytes(protocol_a) == canonical_json_bytes(protocol_b)
    assert selection_a.primary_payload == selection_b.primary_payload
    assert selection_a.reserve_payload == selection_b.reserve_payload
    assert freeze_a.record == freeze_b.record
    assert freeze_a.archive_payload == freeze_b.archive_payload
    assert verify_gate2_v2_identity_freeze(freeze_a.archive_payload) == freeze_a.record


def test_portable_freeze_rejects_member_tampering() -> None:
    freeze = build_gate2_v2_identity_freeze(REPO)
    with zipfile.ZipFile(io.BytesIO(freeze.archive_payload)) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    members["primary_identities.jsonl"] = members["primary_identities.jsonl"].replace(
        b"covoting", b"tampered", 1
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)

    with pytest.raises(ValueError):
        verify_gate2_v2_identity_freeze(buffer.getvalue())


def test_primary_proposal_rebuilds_without_permission_or_provider_calls() -> None:
    commit = _head(REPO)
    proposal_a = build_primary_execution_proposal(REPO, implementation_commit_sha=commit)
    proposal_b = build_primary_execution_proposal(REPO, implementation_commit_sha=commit)

    assert proposal_a == proposal_b
    assert proposal_a.implementation.implementation_commit_sha == commit
    assert proposal_a.provider_calls == 0
    assert proposal_a.execution_authorized is False
    assert proposal_a.grant_present is False
    assert proposal_a.training_authorized is False
    assert proposal_a.round6_authorized is False
    assert proposal_a.u8c_authorized is False
