# Support ticket: checkpoint archive/export job appears wedged — all export routes time out

**Account**: marcusmaldonado15@gmail.com (org user a2a1bf4e-e6d3-45c8-8a1d-81d4df1a343e)
**Training run**: `38b42e5c-9969-54a1-9606-1e341cb5565f:train:0` (Qwen/Qwen3.5-4B, LoRA rank 32)
**Checkpoint**: `tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/sampler_weights/r4sft0-ep2`

## Symptom
Every export route for this sampler checkpoint polls for several minutes and then times out:

1. `tinker_cookbook.weights.download(...)` → long poll → `APITimeoutError` →
   `WeightsDownloadError: Failed to get download URL ... Check that the checkpoint path is
   valid and the checkpoint has not expired.`
2. `tinker checkpoint download <path> --output ...` → `Error: Request timeout`
3. `tinker checkpoint push-hf <path> -r <repo>` → same `Request timeout` after the same
   polling pattern (so the failure is upstream of the transport — presumably the server-side
   archive-build job all three routes wait on).

Reproduced **5+ times over ~8 hours** (2026-07-07 evening through 2026-07-08, US Pacific),
so not a transient queue delay.

## What works (the checkpoint itself is healthy)
- `tinker checkpoint info <path>` returns instantly: 291,856,262 bytes, `checkpoint_type:
  sampler`, `is_lora: true`, `lora_rank: 32`, `expires_at: null`, `public: false`.
- `create_sampling_client(model_path=<path>)` works — we sample from this adapter
  successfully (verified again today).
- `tinker run list` shows the run healthy (`corrupted: false`).

## Possibly relevant
- The run has **sampler checkpoints only** (`last_checkpoint: null` — we saved via
  `save_weights_for_sampler` each epoch, never `save_state`). If sampler-weight archives
  take a different build path than full checkpoints, that path is where this is stuck.
- Four sibling checkpoints exist (`r4sft0-ep1..ep4`, same size). **`sampler_weights/
  r4sft0-ep1` fails identically** (`tinker checkpoint download` → same Request timeout), so
  the condition is RUN-WIDE across this run's sampler checkpoints, not specific to ep2.

## Ask
Kick or requeue the archive/export job for `sampler_weights/r4sft0-ep2` (or the run's
sampler checkpoints generally), or advise if sampler-weight export is expected to be
unavailable in some configurations. The adapter is the artifact of record for a research
pipeline; we have the tinker:// path working for sampling but need a durable local/HF copy.
