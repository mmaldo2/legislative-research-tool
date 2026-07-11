"""Round-5 SFT-v2 EPOCH-3 EXTENSION (user-ratified 2026-07-09, option b): warm-start a
training client from r5sft0-ep2's weights and run ONE more epoch over the identical corpus.

Rationale (REV 5.2 §7): the r5brief0 paired diagnostic showed briefing5 on a RECOVERY
trajectory across the mixed-corpus epochs (ep1 0/20 -> ep2 14/20 vs v1's 20/20) — one more
epoch bets the recovery continues while the new families (64% of the diet) hold. Guards:
selection probe + twins + briefing spot-check BEFORE any registration; ep2 remains the
fallback artifact regardless. Optimizer state resets at the warm-start
(create_training_client_from_state loads weights only) — acceptable at an epoch boundary,
documented.

    PYTHONPATH=. python -m lab.experiments.r5sft_ep3_run
"""

import json
import math
from pathlib import Path

from lab.experiments.r5sft_run import MANIFESTS
from lab.experiments.tinker_runs import (
    assert_within_cap,
    load_corpus_datums,
    projected_sft_cost_usd,
    snapshot_corpus_inputs,
)

EP2_PATH = "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/sampler_weights/r5sft0-ep2"
BATCH = 16
CAP_USD = 30.0  # one epoch projects ~$25.10; user-authorized ~$40 total incl. probes


def main(
    *,
    admission_controller=None,
    admission_decision=None,
    ep2_lineage_manifest: Path | None = None,
) -> None:
    from lab.qualification.admission import (
        AdmissionDeniedError,
        AdmissionPurpose,
        enforce_admission,
    )
    from lab.qualification.canonical import sha256_bytes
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
    if admission_decision.request.run_id != "r5sft0-ep3":
        raise AdmissionDeniedError("epoch-3 run_id differs from its admission decision")
    if "/sampler_weights" in EP2_PATH:
        raise AdmissionDeniedError(
            "epoch-2 URI is sampler weights, not resumable training state; "
            "a lineage wrapper cannot make it loadable"
        )
    if ep2_lineage_manifest is None:
        raise AdmissionDeniedError(
            "epoch-2 remote state requires an admitted local lineage manifest"
        )
    remote_refs = [
        item for item in admission_decision.request.input_artifacts if item.uri == EP2_PATH
    ]
    if len(remote_refs) != 1:
        raise AdmissionDeniedError(
            "epoch-2 state URI is absent or ambiguous in admitted input artifacts"
        )
    remote_ref = remote_refs[0]
    input_payloads = snapshot_corpus_inputs(
        admission_controller,
        admission_decision,
        MANIFESTS,
        extra_paths=(Path(ep2_lineage_manifest),),
    )
    lineage_bytes = input_payloads[Path(ep2_lineage_manifest).resolve()]
    lineage = json.loads(lineage_bytes)
    if (
        lineage.get("schema_version") != "training-state-lineage/v1"
        or lineage.get("remote_state_uri") != EP2_PATH
        or lineage.get("remote_state_sha256") != remote_ref.sha256
    ):
        raise AdmissionDeniedError(
            "epoch-2 local lineage manifest does not pin the admitted remote state"
        )
    lineage_sha256 = sha256_bytes(lineage_bytes)
    from lab.qualification.admission import admitted_output_dir

    output_dir = admitted_output_dir(
        admission_controller, admission_decision, purpose=AdmissionPurpose.TRAINING
    )
    import tinker
    from tinker import types as ttypes
    from tinker_cookbook.hyperparam_utils import get_lr

    datums, meta = load_corpus_datums(MANIFESTS, input_payloads=input_payloads)
    from lab.qualification.admission import enforce_runtime_components
    from lab.qualification.models import ComponentKind

    admission_decision = enforce_runtime_components(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.TRAINING,
        actual={
            ComponentKind.BACKEND: {"tinker"},
            ComponentKind.MODEL: {meta["model"]},
            ComponentKind.MODEL_ADAPTER: {"r5sft0-ep2"},
        },
    )
    projected = projected_sft_cost_usd(
        corpus_tokens=meta["n_tokens"], epochs=1, train_per_mtok=0.67
    )
    assert_within_cap(projected, CAP_USD, what="SFT epoch-3 extension r5sft0")
    require_training_admission()
    lr = get_lr(meta["model"])
    require_training_admission()
    service = tinker.ServiceClient()
    require_training_admission()
    training = service.create_training_client_from_state(EP2_PATH)
    n_batches = math.ceil(len(datums) / BATCH)
    print(f"[r5sft0-ep3] warm-start from ep2; {meta['n_datums']} datums; "
          f"1 epoch x {n_batches} batches; lr={lr:.2e}; projected ${projected:.2f}", flush=True)
    from lab.experiments.tinker_runs import _mean_nll

    losses = []
    for b in range(n_batches):
        batch = datums[b * BATCH : (b + 1) * BATCH]
        require_training_admission()
        fb = training.forward_backward(batch, loss_fn="cross_entropy")
        require_training_admission()
        opt = training.optim_step(ttypes.AdamParams(learning_rate=lr))
        fb_res, _ = fb.result(), opt.result()
        loss = _mean_nll(fb_res)
        if loss is not None:
            losses.append(loss)
        if (b + 1) % 30 == 0:
            print(f"  batch {b + 1}/{n_batches}", flush=True)
    mean_loss = sum(losses) / len(losses) if losses else None
    require_training_admission()
    path = training.save_weights_for_sampler(name="r5sft0-ep3").result().path
    print(f"[r5sft0-ep3] epoch 3: loss={mean_loss} -> {path}", flush=True)
    result = {"checkpoint": str(path), "mean_loss": mean_loss, "lr": lr,
                    "warm_start": EP2_PATH, "projected_usd": projected,
                    "remote_state_authority_sha256": remote_ref.sha256,
                    "remote_state_byte_verified": False,
                    "lineage_manifest_sha256": lineage_sha256,
                    "source_artifacts": [
                        item.model_dump(mode="json")
                        for item in sorted(
                            admission_decision.request.input_artifacts,
                            key=lambda value: value.sha256,
                        )
                    ],
                    "admission_digest": admission_decision.authorization_digest,
                    "output_namespace": admission_decision.request.output_namespace,
                    "run_id": admission_decision.request.run_id}
    output_payload = (json.dumps(result, indent=2) + "\n").encode("utf-8")
    require_training_admission()
    output_dir.mkdir(parents=True, exist_ok=True)
    require_training_admission()
    atomic_write(
        output_dir / "sft_r5sft0_ep3.json",
        output_payload,
    )
    print("R5SFT0-EP3 EXTENSION COMPLETE", flush=True)


if __name__ == "__main__":
    from lab.qualification.admission import AdmissionPurpose
    from lab.qualification.operator import load_operator_context

    _controller, _decision = load_operator_context(expected_purpose=AdmissionPurpose.TRAINING)
    _lineage = next(
        (
            (
                Path(item.uri)
                if Path(item.uri).is_absolute()
                else _controller.workspace_root / item.uri
            )
            for item in _decision.request.input_artifacts
            if item.uri.endswith(".json") and "lineage" in item.uri
        ),
        None,
    )
    main(
        admission_controller=_controller,
        admission_decision=_decision,
        ep2_lineage_manifest=_lineage,
    )
