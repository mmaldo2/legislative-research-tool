# U8B Tinker-native authority correction

Status: **append-only authority correction; DRAFT/BLOCKED**  
Effective: 2026-07-16, for future U8B evidence only  
Canonical record: `lab/qualification/specs/u8b_tinker_native_authority_correction.json`

## Correction

The historical U8B authority required three artifacts that Tinker's publicly documented,
normal supported workflow does not provide: a provider-authenticated immutable weight digest,
a provider-signed lineage/service package, and an explicit provider no-fallback attestation.
Those requirements overreached. They are retired **only for future evidence** by the additive
`u8b-authority-correction/v2` schema.

This correction does not rewrite history. The six historical U8/U8B documents and records named
in the canonical correction remain byte-identical, readable under their original v1 schemas, and
retain their original meaning. Their frozen SHA-256 identities are part of the correction record.

## Threat model

Tinker is assumed honest but fallible. The corrected contract is designed to detect accidental
candidate or checkpoint substitution, stale paths, configuration mistakes, silent fallback,
replay, and local evidence tampering. It does not claim cryptographic protection against a
malicious provider or a compromised local execution environment. That stronger model requires
provider cooperation or trusted execution infrastructure and is outside this research program.

## Required future evidence

Future candidate creation and verification must bind all of the following:

- the exact authenticated Tinker training-run identity and exact base-model identity;
- immutable corrected-corpus, training-configuration, code, runtime, and package identities;
- exact checkpoint and sampler/model paths across save, listing, acquisition, and introspection;
- authenticated checkpoint acquisition through the normal Tinker API;
- the locally computed archive SHA-256 and byte size, with exact archive retention outside
  ordinary Git and a committed content-addressed manifest;
- authenticated endpoint introspection binding the exact `base_model` and `model_path`;
- a nonce-derived invalid/nonexistent-path test that fails loudly;
- frozen candidate-specific behavioral canaries that distinguish the candidate from the base and
  substituted checkpoints;
- canonical hash-chained acquisition journals with timestamps, SDK/API/runtime identity, request
  class, response hashes, endpoint identity, logical and model call counts, and cost; and
- a replayable package for later independent U9 reconstruction and review.

Authenticated API captures and locally hashed archives are not provider-signed evidence. U9
approval is not required to complete U8B: U8B must create a replayable package, while U9 later
performs independent reconstruction and review.

## Ordering and authorization

This correction must be committed before any governed corpus-reconstruction, selection-set,
verifier-readiness, preregistration, or cost artifact. Every such artifact must bind this
correction's record hash and authority commit, and verification must prove that commit is a strict
ancestor of the governed artifact commit.

This correction authorizes no provider operation, training, inference, checkpoint acquisition,
or Round-6 execution. Provider calls are 0, actual cost is $0, U8B is not complete, U8 remains
`DRAFT/BLOCKED`, and U8C and U9 have not started.
