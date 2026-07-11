"""Round 4 renderer golden pins (plan decision 7): a pinned tiny message sequence must render
to pinned token ids — a tinker-cookbook/tokenizer upgrade that changes rendering between the
corpus build and an eval arm breaks the matched-pair byte-identity invariant SILENTLY unless
this fails loudly. Skipped when the isolated training deps are not installed (the suite stays
hermetic without them); ALWAYS run as part of the 1e battery and before any Phase-3/4 run.

Pinned against: tinker-cookbook 0.4.3, Qwen3-8B / Qwen3.5-4B tokenizers (HF snapshots as of
2026-07-05). Moving a pin here = a declared renderer/tokenizer event recorded in the corpus
manifest, never a silent update."""

import hashlib
import json

import pytest

cookbook = pytest.importorskip("tinker_cookbook", reason="requirements-tinker.txt not installed")

_GOLDEN = [
    (
        "Qwen/Qwen3-8B",
        "qwen3_disable_thinking",
        63,
        "2909c774a7968b53ebebed3e1e49c76262be925b65e8f15e9dca44cf59dad1e2",
    ),
    (
        "Qwen/Qwen3.5-4B",
        "qwen3_5_disable_thinking",
        74,
        "dc1410ab272c4414ac786433c09ebc09be20b3b24fa620ee95e236eff5cbd77e",
    ),
]


def _messages():
    from tinker_cookbook.renderers import ToolCall

    tc = ToolCall(
        type="function",
        id="c1",
        function=ToolCall.FunctionBody(name="submit_answer", arguments='{"count": 1}'),
    )
    return [
        {"role": "system", "content": "You are a test."},
        {"role": "user", "content": "Count the votes."},
        {"role": "assistant", "content": "Done.", "tool_calls": [tc]},
        {"role": "tool", "name": "submit_answer", "content": "recorded"},
    ]


@pytest.mark.parametrize(("model", "rname", "n", "sha"), _GOLDEN)
def test_renderer_golden(model, rname, n, sha):
    from huggingface_hub import snapshot_download
    from tinker_cookbook import renderers
    from transformers import AutoTokenizer

    try:
        snapshot = snapshot_download(model, local_files_only=True)
        tok = AutoTokenizer.from_pretrained(snapshot, local_files_only=True)
    except Exception:  # noqa: BLE001 - dependency-specific offline cache errors vary
        pytest.skip(f"renderer tokenizer {model} is not present in the offline cache")
    r = renderers.get_renderer(rname, tok, model_name=model)
    toks = list(r.build_generation_prompt(_messages()).to_ints())
    assert len(toks) == n
    assert hashlib.sha256(json.dumps(toks).encode()).hexdigest() == sha
