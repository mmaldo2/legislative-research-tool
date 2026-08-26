from __future__ import annotations

import copy
import os
import socket
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.historical_corpus_reproducer import (
    _deny_network,
    _install_outbound_socket_denial,
)
from lab.qualification.u8b_corpus_authentication import (
    U8BCorpusAuthentication,
    build_u8b_corpus_authentication,
    derive_corpus_identities,
    hash_rendered_rows,
    require_reproduced_hash,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


def _toy_rows() -> list[dict]:
    return [
        {
            "template_id": "toy",
            "prompt": "p1",
            "messages": [
                {"role": "user", "content": "question"},
                {"role": "tool", "content": "observation"},
                {"role": "assistant", "content": "answer"},
            ],
        },
        {
            "template_id": "toy",
            "prompt": "p2",
            "messages": [{"role": "assistant", "content": "second"}],
        },
    ]


def _toy_renderer(row: dict) -> tuple[list[int], list[int]]:
    tokens = list(canonical_json_bytes(row))
    return tokens, [1] * len(tokens)


def test_datum_hash_must_fire_for_content_order_message_tool_and_renderer_changes() -> None:
    rows = _toy_rows()
    expected = hash_rendered_rows(rows, _toy_renderer)
    changed = copy.deepcopy(rows)
    changed[0]["prompt"] = "changed"
    altered_message = copy.deepcopy(rows)
    altered_message[0]["messages"][2]["content"] = "different answer"
    altered_tool = copy.deepcopy(rows)
    altered_tool[0]["messages"][1]["content"] = "different observation"

    for candidate in (changed, list(reversed(rows)), altered_message, altered_tool):
        with pytest.raises(ValueError, match="datum-level corpus hash mismatch"):
            require_reproduced_hash(expected, hash_rendered_rows(candidate, _toy_renderer))

    def changed_renderer(row: dict) -> tuple[list[int], list[int]]:
        tokens, weights = _toy_renderer(row)
        return [0, *tokens], [1, *weights]

    with pytest.raises(ValueError, match="datum-level corpus hash mismatch"):
        require_reproduced_hash(expected, hash_rendered_rows(rows, changed_renderer))


def test_filename_and_raw_trace_cannot_rescue_failed_authentication() -> None:
    with pytest.raises(ValueError, match="datum-level corpus hash mismatch"):
        require_reproduced_hash("a" * 64, "b" * 64, raw_trace_payload=b"same filename")


def test_historical_reproducer_network_guard_must_fire() -> None:
    with pytest.raises(RuntimeError, match="network access is forbidden"):
        _deny_network()


def test_historical_reproducer_installs_all_outbound_socket_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "create_connection", socket.create_connection)
    monkeypatch.setattr(socket.socket, "connect", socket.socket.connect)
    monkeypatch.setattr(socket.socket, "connect_ex", socket.socket.connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", socket.socket.sendto)
    if hasattr(socket.socket, "sendmsg"):
        monkeypatch.setattr(socket.socket, "sendmsg", socket.socket.sendmsg)
    _install_outbound_socket_denial()

    assert socket.create_connection is _deny_network
    assert socket.socket.connect is _deny_network
    assert socket.socket.connect_ex is _deny_network
    assert socket.socket.sendto is _deny_network


def test_retrospective_message_and_byte_identities_are_order_sensitive() -> None:
    payload = b"\n".join(canonical_json_bytes(row) for row in _toy_rows()) + b"\n"
    identities = derive_corpus_identities(payload)
    reordered = derive_corpus_identities(
        b"\n".join(canonical_json_bytes(row) for row in reversed(_toy_rows())) + b"\n"
    )
    assert identities.row_count == 2
    assert identities.message_count == 4
    assert identities.file_sha256 != reordered.file_sha256
    assert identities.canonical_row_sequence_sha256 != reordered.canonical_row_sequence_sha256
    assert (
        identities.canonical_message_sequence_sha256 != reordered.canonical_message_sequence_sha256
    )


def test_stored_historical_authentication_is_canonical_and_zero_provider(repo: Path) -> None:
    stored_path = repo / "lab/qualification/specs/u8b_corpus_authentication.json"
    stored = U8BCorpusAuthentication.model_validate_json(stored_path.read_bytes())
    assert stored.all_corpora_authenticated is True
    assert [item.n_datums for item in stored.corpora] == [221, 184, 326, 493]
    assert [item.n_tokens for item in stored.corpora] == [4517450, 4490586, 7113111, 9516575]
    assert stored.provider_calls == 0
    assert stored.tinker_calls == 0
    assert stored.model_calls == 0
    assert stored.actual_cost_usd == "0.00"
    assert canonical_json_bytes(stored) == stored_path.read_bytes()


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("corpora", 0, "n_tokens"), 1),
        (("corpora", 0, "manifest_commit_sha"), "0" * 40),
        (("corpora", 0, "reproduced_datum_hash"), "a" * 64),
    ],
)
def test_rehashed_nested_authentication_substitution_must_fire(
    repo: Path, path: tuple[object, ...], value: object
) -> None:
    stored = U8BCorpusAuthentication.model_validate_json(
        (repo / "lab/qualification/specs/u8b_corpus_authentication.json").read_bytes()
    )
    payload = copy.deepcopy(stored.model_dump(mode="json"))
    target: object = payload
    for part in path[:-1]:
        target = target[part]  # type: ignore[index]
    target[path[-1]] = value  # type: ignore[index]
    if path[-1] == "reproduced_datum_hash":
        payload["corpora"][0]["committed_datum_hash"] = value
    payload["record_sha256"] = sha256_digest(
        {key: item for key, item in payload.items() if key != "record_sha256"}
    )
    with pytest.raises(ValidationError):
        U8BCorpusAuthentication.model_validate_json(canonical_json_bytes(payload))


@pytest.mark.skipif(
    os.environ.get("U8B_FULL_CORPUS_REBUILD") != "1",
    reason="set U8B_FULL_CORPUS_REBUILD=1 for the memory-intensive full historical rebuild",
)
def test_full_historical_authentication_rebuild_matches_stored(repo: Path) -> None:
    rebuilt = build_u8b_corpus_authentication(repo)
    stored = (repo / "lab/qualification/specs/u8b_corpus_authentication.json").read_bytes()
    assert canonical_json_bytes(rebuilt) == stored
