# U8B source-authority correction

Status: **authority only; no scientific outcome and no execution authorization**.

This append-only correction supersedes only the unnecessarily strong assumption that every
gitignored historical trajectory and sidecar needed a separately precommitted byte hash before
an exported Round-5 SFT corpus could be authenticated. It does not rewrite the July 16 blocked
preflight records. Their bytes and original fail-closed conclusion remain frozen evidence.

The correction was triggered by local historical-raw availability failure. It is effective before
corpus regrading, provider contact, training, candidate creation, or any Round-6 scientific result.

## Corrected evidence hierarchy

1. The contemporaneously committed Round-5 corpus manifest and its historical commit are the
   prospective authority for source parameters, policy, module hashes, renderer, tokenizer,
   package versions, and the datum-level corpus hash.
2. A local historical exported corpus is authenticated only when independently rendering every
   complete exported conversation reproduces the manifest's datum-level hash exactly.
3. Canonical message hashes and complete file-byte hashes computed after that reproduction are
   retrospective derived identities. They are not described as contemporaneous commitments.
4. The exported SFT conversation is the training object. Regrading uses only its authenticated
   messages plus independently reproducible task and gold authority.
5. Missing authenticated messages, observations, task parameters, or gold require rejection and
   later regeneration. A raw trace cannot rescue the datum.
6. Gitignored raw trajectories and sidecars are diagnostic or exclusion-only evidence. They may
   expand exposure, but cannot establish eligibility, correctness, grounding, or non-exposure.
7. Rejected-row exposure uses the complete prospective generator population or a conservative
   superset. If exact support cannot be reconstructed, the entire support domain is exposed.

The threat model covers accidental corruption or substitution and honest-but-fallible operation.
It does not claim protection against malicious replacement before the first committed manifest.

## Prospectively authoritative manifests

- `r5teach0-covoting`: commit `4adac368f5f8285abaf36e05cd483f8b4a0308aa`
- `r5teach2-covoting`: commit `273ac6e9bbbc65851832aaa4454508e11e3675e5`
- `r5teach3-pairwise2`: commit `4adac368f5f8285abaf36e05cd483f8b4a0308aa`
- `r5dist0-party-at-vote`: commit `6346c39161ef0f317d51bdc43d3da7601f5312bb`

The canonical machine-readable correction freezes the exact manifest bytes, datum hashes,
renderer/tokenizer and package pins, generating policies, and all preserved predecessor hashes.

Provider calls: **0**. External cost: **$0.00**. Candidate created: **false**. Round-6 execution
authorized: **false**. U8B complete: **false**.
