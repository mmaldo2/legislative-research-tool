"""Standalone worker that re-renders one corpus from an isolated historical checkout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
from pathlib import Path


def _deny_network(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("network access is forbidden during historical corpus reproduction")


def _install_outbound_socket_denial() -> None:
    socket.create_connection = _deny_network
    socket.socket.connect = _deny_network
    socket.socket.connect_ex = _deny_network
    socket.socket.sendto = _deny_network
    if hasattr(socket.socket, "sendmsg"):
        socket.socket.sendmsg = _deny_network


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    args = parser.parse_args()

    checkout = args.checkout.resolve()
    sys.path.insert(0, str(checkout))
    _install_outbound_socket_denial()

    import huggingface_hub.constants as hub_constants

    if not hub_constants.HF_HUB_OFFLINE or os.environ.get("TRANSFORMERS_OFFLINE") != "1":
        raise RuntimeError("offline mode was not frozen before interpreter startup")

    from tinker_cookbook import renderers as cb_renderers
    from tinker_cookbook import tokenizer_utils

    from lab.experiments import sft_corpus

    loaded_module = Path(sft_corpus.__file__).resolve()
    if not loaded_module.is_relative_to(checkout):
        raise RuntimeError("historical renderer was not loaded from the isolated checkout")

    manifest = json.loads(args.manifest.read_bytes())
    model = manifest["tokenizer_model"]
    tokenizer = tokenizer_utils.get_tokenizer(model)
    renderer = cb_renderers.get_renderer(manifest["renderer"], tokenizer, model_name=model)
    digest = hashlib.sha256()
    n_datums = 0
    n_tokens = 0
    for line in args.corpus.read_bytes().decode("utf-8").splitlines():
        row = json.loads(line)
        _, _, tokens, weights = sft_corpus.render_corpus_conversation(
            row["template_id"], row["prompt"], row["messages"], renderer
        )
        digest.update(json.dumps([tokens, weights], separators=(",", ":")).encode())
        n_datums += 1
        n_tokens += len(tokens)

    result = {
        "corpus_hash": digest.hexdigest(),
        "historical_sft_corpus_sha256": hashlib.sha256(loaded_module.read_bytes()).hexdigest(),
        "n_datums": n_datums,
        "n_tokens": n_tokens,
        "outbound_socket_denial_enforced": True,
        "offline_mode_enforced": True,
    }
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
