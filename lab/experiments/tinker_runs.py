"""Round 4 training-run assembly: SFT config + the contingent RL loop over tinker-cookbook
primitives, and the TRAINING-side spend control (plan decision 12 — training tokens never flow
through the driver's sampling meter, so the pre-launch cost gate lives here). Module-hashed from
Phase 1 so checkpoint provenance witnesses these bytes as they evolve.

Phase-1 scope: the pre-launch cost gate only (pure, hermetic). The SFT/RL loop assembly lands in
Phase 4/5 behind REV 4.10/4.11; ALL tinker imports in this module are function-local (the same
boundary contract as lab/openmodel_driver.py)."""


def projected_sft_cost_usd(
    *, corpus_tokens: int, epochs: int, train_per_mtok: float
) -> float:
    """Every token in a Datum passes forward+backward per epoch (masking affects loss, not
    cost): cost = corpus_tokens x epochs x train price."""
    return corpus_tokens * epochs * train_per_mtok / 1_000_000


def assert_within_cap(projected_usd: float, cap_usd: float, *, what: str) -> None:
    """The pre-launch gate: a training launch whose PROJECTED cost exceeds the passed cap raises
    BEFORE any paid call — overage is a named user decision by construction."""
    if projected_usd > cap_usd:
        raise RuntimeError(
            f"{what}: projected ${projected_usd:.2f} exceeds the cap ${cap_usd:.2f}; "
            f"halting before launch (operator decision required)"
        )


# ====================================================================================
# Phase-4 SFT assembly (REV 4.10). ALL tinker imports function-local (the pinned
# boundary contract). The trainer re-renders the corpus through the SAME shared
# renderer function the exporter hashed with — hash inequality = REFUSE to train.
# ====================================================================================


def load_corpus_datums(corpus_manifest_paths, *, max_epochs_probe=None):
    """Corpus conversations -> tinker Datums, with the HASH VERIFY gate: re-render every
    kept row through sft_corpus.render_corpus_conversation and require EACH manifest's
    Datum-level hash to match — the trainer trains on byte-identical data or not at all.
    Accepts one manifest path or a list (the r4teach0/r4teach1 split: generation was
    stamp-hash-partitioned across two run_ids). Returns (datums, meta)."""
    import hashlib
    import json
    from pathlib import Path

    from tinker_cookbook import renderers as cb_renderers
    from tinker_cookbook import tokenizer_utils
    from tinker_cookbook.supervised.common import datum_from_model_input_weights

    from lab.experiments.sft_corpus import render_corpus_conversation

    paths = (
        [corpus_manifest_paths]
        if isinstance(corpus_manifest_paths, (str, Path))
        else list(corpus_manifest_paths)
    )
    datums = []
    n_tokens = 0
    hashes = []
    model = renderer = tokenizer = None
    manifests = []
    for path in paths:
        mpath = Path(path)
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        manifests.append(manifest)
        corpus_path = mpath.parent / manifest["corpus_path"]
        if model is None:
            model = manifest["tokenizer_model"]
            tokenizer = tokenizer_utils.get_tokenizer(model)
            renderer = cb_renderers.get_renderer(
                manifest["renderer"], tokenizer, model_name=model
            )
        elif manifest["tokenizer_model"] != model:
            raise RuntimeError("corpus manifests disagree on the tokenizer model")
        h = hashlib.sha256()
        for line in corpus_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            mi, weights, tokens, w = render_corpus_conversation(
                row["template_id"], row["prompt"], row["messages"], renderer
            )
            h.update(json.dumps([tokens, w], separators=(",", ":")).encode())
            n_tokens += len(tokens)
            datums.append(datum_from_model_input_weights(mi, weights))
        got = h.hexdigest()
        if got != manifest["corpus_hash_datum_level"]:
            raise RuntimeError(
                f"CORPUS HASH MISMATCH [{mpath.name}]: manifest "
                f"{manifest['corpus_hash_datum_level'][:12]} != re-render {got[:12]} — "
                f"renderer/tokenizer drifted since export; do not train"
            )
        hashes.append(got)
    return datums, {
        "model": model,
        "n_datums": len(datums),
        "n_tokens": n_tokens,
        "corpus_hash": hashes if len(hashes) > 1 else hashes[0],
        "source_manifest": manifests if len(manifests) > 1 else manifests[0],
    }


def run_sft(
    corpus_manifest_path,
    *,
    epochs: int = 4,
    batch_size: int = 16,
    lora_rank: int = 32,
    cap_usd: float = 30.0,
    train_per_mtok: float = 0.67,
    run_name: str = "r4sft0",
):
    """The Phase-4 LoRA SFT run (REV 4.10-pinned config): hash-verified corpus -> Tinker
    training client -> per-epoch checkpoints. Pre-launch cost gate BEFORE any paid call.
    Returns {checkpoints: [(epoch, sampler_path, mean_loss)], meta}."""
    import json
    import math

    import tinker
    from tinker import types as ttypes
    from tinker_cookbook.hyperparam_utils import get_lr

    datums, meta = load_corpus_datums(corpus_manifest_path)
    projected = projected_sft_cost_usd(
        corpus_tokens=meta["n_tokens"], epochs=epochs, train_per_mtok=train_per_mtok
    )
    assert_within_cap(projected, cap_usd, what=f"SFT launch {run_name}")
    lr = get_lr(meta["model"])  # the cookbook 10x-LoRA rule
    service = tinker.ServiceClient()
    training = service.create_lora_training_client(
        base_model=meta["model"], rank=lora_rank
    )
    # CAPABILITY PREFLIGHT (round-5 lesson, user-directed 2026-07-09): validate every
    # external assumption the run's FUTURE depends on BEFORE the paid loop, at ~$0. The
    # r5sft0 lineage saved sampler weights only, and the continuation plan (epoch
    # extension / RLVR-from-adapter) died on "sampler weights cannot be loaded for
    # training" — discovered only AFTER $50 of training. Here: save training state at
    # step 0 and LOAD it back, proving the save->continue cycle end-to-end for THIS
    # lineage before any token is paid.
    pre_path = training.save_state(name=f"{run_name}-preflight").result().path
    service.create_training_client_from_state(str(pre_path))
    print(f"[{run_name}] PREFLIGHT OK: save_state -> from_state round-trip ({pre_path})",
          flush=True)
    checkpoints = []
    n_batches = math.ceil(len(datums) / batch_size)
    print(
        f"[{run_name}] {meta['n_datums']} datums / {meta['n_tokens']} tokens; "
        f"{epochs} epochs x {n_batches} batches; lr={lr:.2e}; projected ${projected:.2f}",
        flush=True,
    )
    for epoch in range(epochs):
        losses = []
        for b in range(n_batches):
            batch = datums[b * batch_size : (b + 1) * batch_size]
            fb = training.forward_backward(batch, loss_fn="cross_entropy")
            opt = training.optim_step(ttypes.AdamParams(learning_rate=lr))
            fb_res, _ = fb.result(), opt.result()  # submit both, then await (one clock cycle)
            loss = _mean_nll(fb_res)
            if loss is not None:
                losses.append(loss)
        mean_loss = sum(losses) / len(losses) if losses else None
        path = training.save_weights_for_sampler(name=f"{run_name}-ep{epoch + 1}").result().path
        # Round 5 (user-ratified): ALSO save training state per epoch — sampler weights
        # cannot seed continued training (epoch extensions, RLVR-from-adapter); these can.
        state = training.save_state(name=f"{run_name}-state-ep{epoch + 1}").result().path
        checkpoints.append((epoch + 1, str(path), mean_loss, str(state)))
        print(f"[{run_name}] epoch {epoch + 1}: loss={mean_loss} -> {path} "
              f"(state: {state})", flush=True)
    out = {
        "checkpoints": checkpoints,
        "meta": {k: v for k, v in meta.items() if k != "source_manifest"},
        "lr": lr,
        "epochs": epochs,
        "batch_size": batch_size,
        "lora_rank": lora_rank,
        "projected_usd": projected,
    }
    from lab.harness import RUNS_DIR

    (RUNS_DIR / f"sft_{run_name}.json").write_text(
        json.dumps(out, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return out


def _mean_nll(fb_result) -> float | None:
    """Best-effort mean NLL from a forward_backward result (shape varies by SDK version);
    None when unavailable — loss is a PROGRESS indicator here, checkpoint selection is by
    the dev-train PROBE rollouts (REV 4.10), never by loss."""
    try:
        outputs = getattr(fb_result, "loss_fn_outputs", None) or []
        vals = []
        for o in outputs:
            v = o.get("loss:sum") if isinstance(o, dict) else getattr(o, "loss", None)
            if v is not None:
                vals.append(float(v))
        return sum(vals) / len(vals) if vals else None
    except Exception:  # noqa: BLE001 — diagnostics only
        return None
