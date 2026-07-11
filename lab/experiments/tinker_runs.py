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


def load_corpus_datums(
    corpus_manifest_paths, *, max_epochs_probe=None, input_payloads=None
):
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
        manifest_bytes = (
            input_payloads[mpath.resolve()]
            if input_payloads is not None
            else mpath.read_bytes()
        )
        manifest = json.loads(manifest_bytes)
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
        corpus_bytes = (
            input_payloads[corpus_path.resolve()]
            if input_payloads is not None
            else corpus_path.read_bytes()
        )
        for line in corpus_bytes.decode("utf-8").splitlines():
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


def corpus_input_paths(corpus_manifest_paths, *, manifest_payloads=None):
    """Return every local byte source the trainer consumes: manifests and their corpora."""
    import json
    from pathlib import Path, PurePosixPath

    from lab.qualification.admission import AdmissionDeniedError

    manifests = (
        [Path(corpus_manifest_paths)]
        if isinstance(corpus_manifest_paths, (str, Path))
        else [Path(path) for path in corpus_manifest_paths]
    )
    paths = []
    for manifest_path in manifests:
        manifest_bytes = (
            manifest_payloads[manifest_path.resolve()]
            if manifest_payloads is not None
            else manifest_path.read_bytes()
        )
        manifest = json.loads(manifest_bytes)
        raw_corpus_path = manifest["corpus_path"]
        if not isinstance(raw_corpus_path, str):
            raise AdmissionDeniedError("corpus_path must be a normalized relative POSIX path")
        relative = PurePosixPath(raw_corpus_path)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or "\\" in raw_corpus_path
            or ":" in relative.parts[0]
        ):
            raise AdmissionDeniedError("corpus_path must be a normalized relative POSIX path")
        manifest_root = manifest_path.parent.resolve()
        corpus_path = (manifest_root / Path(*relative.parts)).resolve()
        if not corpus_path.is_relative_to(manifest_root):
            raise AdmissionDeniedError("corpus_path escapes its manifest directory")
        paths.extend((manifest_path, corpus_path))
    return tuple(paths)


def snapshot_corpus_inputs(
    controller, decision, corpus_manifest_paths, *, extra_paths=()
):
    """Snapshot and verify every local byte source before paid training.

    Corpus paths are derived from the same manifest bytes that are subsequently parsed, so a
    path swap cannot make verification bless one manifest while training consumes another.
    """
    from pathlib import Path

    from lab.qualification.admission import (
        _confined_workspace_path,
        verify_input_artifact_payloads,
    )

    manifests = (
        [Path(corpus_manifest_paths)]
        if isinstance(corpus_manifest_paths, (str, Path))
        else [Path(path) for path in corpus_manifest_paths]
    )
    manifest_payloads = {}
    for raw_path in manifests:
        path = _confined_workspace_path(controller, raw_path, allow_absolute=True)
        if path in manifest_payloads:
            raise RuntimeError("duplicate corpus manifest input")
        manifest_payloads[path] = path.read_bytes()
    all_paths = corpus_input_paths(manifests, manifest_payloads=manifest_payloads)
    payloads = dict(manifest_payloads)
    for raw_path in (*all_paths, *tuple(extra_paths)):
        path = _confined_workspace_path(controller, Path(raw_path), allow_absolute=True)
        payloads.setdefault(path, path.read_bytes())
    return verify_input_artifact_payloads(controller, decision, payloads)


def run_sft(
    corpus_manifest_path,
    *,
    epochs: int = 4,
    batch_size: int = 16,
    lora_rank: int = 32,
    cap_usd: float = 30.0,
    train_per_mtok: float = 0.67,
    run_name: str = "r4sft0",
    admission_controller=None,
    admission_decision=None,
):
    """The Phase-4 LoRA SFT run (REV 4.10-pinned config): hash-verified corpus -> Tinker
    training client -> per-epoch checkpoints. Pre-launch cost gate BEFORE any paid call.
    Returns {checkpoints: [(epoch, sampler_path, mean_loss)], meta}."""
    from lab.qualification.admission import (
        AdmissionDeniedError,
        AdmissionPurpose,
        enforce_admission,
    )
    from lab.qualification.store import atomic_write

    def require_training_admission():
        nonlocal admission_decision
        admission_decision = enforce_admission(
            admission_controller,
            admission_decision,
            purpose=AdmissionPurpose.TRAINING,
        )
        return admission_decision

    require_training_admission()
    import json
    import math

    input_payloads = snapshot_corpus_inputs(
        admission_controller, admission_decision, corpus_manifest_path
    )
    if admission_decision.request.run_id != run_name:
        raise AdmissionDeniedError("training run_id differs from its admission decision")
    from lab.qualification.admission import admitted_output_dir

    output_dir = admitted_output_dir(
        admission_controller, admission_decision, purpose=AdmissionPurpose.TRAINING
    )
    output_path = (output_dir / f"sft_{run_name}.json").resolve()
    if output_path.parent != output_dir.resolve():
        raise AdmissionDeniedError("training run_id escapes its admitted output namespace")
    datums, meta = load_corpus_datums(
        corpus_manifest_path, input_payloads=input_payloads
    )
    from lab.qualification.admission import enforce_runtime_components
    from lab.qualification.models import ComponentKind

    admission_decision = enforce_runtime_components(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.TRAINING,
        actual={
            ComponentKind.BACKEND: {"tinker"},
            ComponentKind.MODEL: {meta["model"]},
        },
    )
    projected = projected_sft_cost_usd(
        corpus_tokens=meta["n_tokens"], epochs=epochs, train_per_mtok=train_per_mtok
    )
    assert_within_cap(projected, cap_usd, what=f"SFT launch {run_name}")
    require_training_admission()
    import tinker
    from tinker import types as ttypes
    from tinker_cookbook.hyperparam_utils import get_lr

    lr = get_lr(meta["model"])  # the cookbook 10x-LoRA rule
    require_training_admission()
    service = tinker.ServiceClient()
    require_training_admission()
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
    require_training_admission()
    pre_path = training.save_state(name=f"{run_name}-preflight").result().path
    require_training_admission()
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
            require_training_admission()
            fb = training.forward_backward(batch, loss_fn="cross_entropy")
            require_training_admission()
            opt = training.optim_step(ttypes.AdamParams(learning_rate=lr))
            fb_res, _ = fb.result(), opt.result()  # submit both, then await (one clock cycle)
            loss = _mean_nll(fb_res)
            if loss is not None:
                losses.append(loss)
        mean_loss = sum(losses) / len(losses) if losses else None
        require_training_admission()
        path = training.save_weights_for_sampler(name=f"{run_name}-ep{epoch + 1}").result().path
        # Round 5 (user-ratified): ALSO save training state per epoch — sampler weights
        # cannot seed continued training (epoch extensions, RLVR-from-adapter); these can.
        require_training_admission()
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
        "admission_digest": admission_decision.authorization_digest,
        "source_artifacts": [
            item.model_dump(mode="json")
            for item in sorted(
                admission_decision.request.input_artifacts, key=lambda value: value.sha256
            )
        ],
        "output_namespace": admission_decision.request.output_namespace,
        "run_id": run_name,
    }
    output_payload = (json.dumps(out, indent=2, default=str) + "\n").encode("utf-8")
    require_training_admission()
    output_dir.mkdir(parents=True, exist_ok=True)
    require_training_admission()
    atomic_write(
        output_path,
        output_payload,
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
