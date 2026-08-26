# U8B external-lineage phase-one result

Date: 2026-07-16  
Branch: `codex/u8b-external-lineage`  
Implementation commit: `9d1b5410a5f4683d3c7b83b6cc40324f803de42e`  
Machine record: `lab/qualification/specs/u8b_predecessor_blocker.json`  
Record SHA-256: `9e5d66967358760a74bb69774a33518dca1a2f293bc1b64e048a6167dbf5d9d1`

## Decision

Stopping decision **A** applies: there is no exact fresh Round-6 candidate in the committed
repository or its reachable history. U8B therefore cannot authenticate an external lineage.
The smallest unmet predecessor is a separately authorized fresh-candidate creation task that
captures the required lineage evidence while training.

This is a successful phase-one blocker determination, not U8B completion. U8 remains
`DRAFT/BLOCKED`; claims, Round-6 execution, U8C freeze/execution, and U9 remain unauthorized.
No provider authentication, provider call, model inference, training operation, upload, or paid
operation occurred. Provider calls: `0`. Cost: `$0.00`.

## Repository and history inventory

The audit began from the required U8A state at
`4ee7e36c067ff1381f9fd34cdf57a624d648db3e`, with only the two protected untracked paths
present, and created `codex/u8b-external-lineage`. The protected paths were neither read nor
modified.

The committed evidence supports the following conclusions:

- `round6_candidate_adapter` is only a symbolic role in U7/U7r2. Cells C and D contain no
  candidate adapter ID, provider sampler path, checkpoint identity, or immutable weight hash.
- `lab/runs/sft_r5sft0.json` binds `r5sft0-ep2` to a concrete historical Tinker path, but the
  adopted correction withdraws its certification and permits diagnostic use only.
- `lab/runs/sft_r5sft1.json` binds `r5sft1-ep3` to a concrete historical Tinker path and training
  state, but it is a pre-repair Round-5 continuation and is not the U8 candidate.
- The intended external-lineage authority, corrected-corpus manifest, and provider envelope are
  absent at the implementation commit.
- `git log -S round6_candidate_adapter` traces the name to preregistration and verifier changes,
  not candidate creation. A history search for a Round-6/candidate Tinker URI returned no commit.
  No commit touches `lab/qualification/external_lineage/round6_candidate/`.
- The only matching reachable object outside the current verifier set is the adapter-prohibition
  test; it does not contain candidate lineage evidence.

The machine record binds that history conclusion, not only the expected-path snapshot. Its scan
covers every candidate-relevant UTF-8 blob introduced, changed, or deleted across every ancestor
of the implementation commit, including Python registries, extensionless manifests, and opaque
candidate identifiers. Test fixtures, two exact frozen verifier-source paths, and the
schema-validated blocker record itself are classified as non-candidate. It examined 136 distinct
revision/path/blob identities with manifest SHA-256
`6e737a579e42192bba3bd5ad90f9061cf62544f6c4acc1db1463d469aeced991`; inventory SHA-256 is
`8336bc84b0fb89b89494e2fe7867a7adfb8372da9e69828c3f3c90c935cd5c32`. Any concrete Round-6
identity or Tinker path at an unexpected path, including a later-deleted one, stops Decision A.

The repository-only availability assessment is
`2b2c8ddc20f3b95dcf75cfdaa2e141062698ea36da4315e4386d0f8fe3cfe445`.
It binds ten committed source artifacts at the implementation commit. Their exact common basis
set, used by every matrix row, is:

```text
1b5486b975fad863bb6fd95bd2f84d40239f6d49e9eefa3f2259d633574d4193
1d74d803c771310899d208645dd8d09ce35cf05901fd5236fdf93be0ff8f82d9
28d5f01e607bf964ad7659e3b613db7a305260b6fecd58e67572a905993ece81
3c23a14c47eed1eb8ee66781dc8ba6f7e2dc5cef8e9853f7c1c3688f81150d50
3d85e743f174369a44dddda06bc24354c470b81a7c80f9bf66ee4edc95a09e12
5dd96abf9b70e8d1e233404298ad0c24ac60d405d94fed672dd803b08958d222
63c94437a10d11c4198e0b1a474276a168f612811ea4707e6d184352ab049a78
ae31e8c6958d4960c936e5d5a56a5498fa4795d8c11ebe01c6cfaeb5b4f31fd9
b0d5fce4897dddc574f164f6279510321f4ad6e0eb3cc4061fe955d95b5bde0e
fcdeefebd0607c08cae3fb5e6486fba080a9aa0e6ee83fa63a1d06518a2412d9
```

## Ten-proposition evidence matrix

For every row below: local basis is the exact ten-hash set above at implementation commit
`9d1b5410a5f4683d3c7b83b6cc40324f803de42e`; evidence class is
`committed_absence_observation`; exact-candidate authentication is `false`; authorized external
operation is `none_no_candidate`; transmitted data is `none`; expected cost is `$0.00`; and the
verdict is `missing_predecessor`. The canonical JSON contains the full proposition text and all
fields without abbreviation.

| Missing proposition / reason | Expected local artifact | Expected authentic receipt |
|---|---|---|
| `applicable_canary_evidence_missing` | `provider_evidence_envelope.json` | Provider-bound canary challenge and response receipt |
| `checkpoint_selection_evidence_missing` | `adapter_lineage_authority.json` | Precommitted checkpoint-selection record |
| `corrected_corpus_manifest_missing` | `corrected_training_corpus_manifest.json` | Canonical corrected-corpus manifest |
| `exact_round6_candidate_identity_missing` | `adapter_lineage_authority.json` | Fresh training-run and candidate identity record |
| `immutable_candidate_weight_identity_missing` | `adapter_lineage_authority.json` | Adapter archive digest bound to provider path |
| `immutable_checkpoint_identity_missing` | `adapter_lineage_authority.json` | Checkpoint archive digest bound to provider path |
| `provider_endpoint_identity_missing` | `provider_evidence_envelope.json` | Endpoint introspection naming the exact model path |
| `provider_no_fallback_evidence_missing` | `provider_evidence_envelope.json` | Explicit provider no-fallback attestation |
| `provider_signed_binding_evidence_missing` | `provider_evidence_envelope.json` | Provider-signed lineage and service-binding envelope |
| `training_configuration_evidence_missing` | `adapter_lineage_authority.json` | Canonical training configuration and runtime lock |

The full expected paths are all beneath
`lab/qualification/external_lineage/round6_candidate/` and are preserved exactly in the
machine record.

## Installed SDK and official public contract audit

The installed `tinker` package is version `0.22.7`. Eight public SDK surfaces were hashed without
initializing a service client; observation SHA-256:
`fea2f26cb1beb3455e7f60fae38ce0ce21f11b298603be602fbeb95c1bc23080`.
The response schemas expose paths and metadata, not the complete authenticated package required by
the frozen verifier.

Official public documentation establishes partial support:

- [Weights and checkpoints](https://tinker-docs.thinkingmachines.ai/tutorials/core-concepts/weights/)
  documents persistent sampler paths, checkpoint listing, archive download, and creation of a
  sampling client from an exact `model_path`.
- [RestClient](https://tinker-docs.thinkingmachines.ai/tinker/api-reference/restclient/)
  documents checkpoint metadata and sampler introspection returning `base_model` and `model_path`.
- [CheckpointArchiveUrlResponse](https://tinker-docs.thinkingmachines.ai/tinker/api-reference/types/checkpointarchiveurlresponse/)
  documents a signed download URL and expiry. That signature authorizes archive retrieval; the
  documentation does not present it as a signature over lineage or archive contents.
- [ServiceClient](https://tinker-docs.thinkingmachines.ai/tinker/api-reference/serviceclient/)
  documents selecting saved weights by `model_path`.
- [OpenAI-compatible inference](https://tinker-docs.thinkingmachines.ai/tinker/compatible-apis/openai/)
  documents using a sampler-weight path as the model name at a public endpoint.
- [Public types](https://tinker-docs.thinkingmachines.ai/tinker/api-reference/types/) enumerate
  checkpoint, training-run, sampler, save, and archive response types.

The audited public interface does **not publicly document** three frozen U8B requirements:

1. a provider-authenticated immutable adapter/checkpoint content digest;
2. a provider-signed package binding service, endpoint, base, adapter, and checkpoint; and
3. an explicit endpoint no-fallback attestation.

Therefore the existing frozen contract is not satisfiable from the publicly documented interface
alone. This is not a claim that Tinker cannot provide the evidence through a private/support
interface. After a fresh candidate exists, U8B requires either provider confirmation of those
surfaces or an explicitly authorized authority revision that preserves the underlying substitution
threat model.

## Adversarial verifier review

The review attempted the strongest plausible substitutions and rejected each one:

- A symbolic candidate label is not an external identity.
- A historical Tinker path is not evidence for a fresh candidate; both known paths are ineligible.
- A provider path is an identifier, not by itself an immutable content digest.
- A signed download URL is not a provider signature over lineage, endpoint binding, or content.
- Unsigned `base_model`/`model_path` introspection is useful binding evidence but cannot satisfy the
  frozen provider-signed envelope predicate.
- Passing a sampler path as `model` selects a checkpoint but does not explicitly attest no fallback.
- Absence from public docs supports only `not_publicly_documented`, never provider impossibility.
- Provider metadata lookup cannot cure the earliest failure: no exact fresh candidate exists to
  query. Making an authenticated call in phase one would add exposure and cost without changing
  decision A.

The tests must fire on a deleted matrix row, substituted basis hash, substituted SDK inventory or
content, false U8B/Round-6 promotion, noncanonical bytes, and credential-shaped durable content.

## Exact predecessor and required capture

A separately authorized candidate-creation task must precommit the corrected corpus, training
configuration, runtime, and checkpoint-selection rule before training. During creation it must
capture:

1. corrected corpus file hashes and row counts;
2. canonical training configuration, dependency lock, and runtime identity;
3. fresh run, base, adapter, checkpoint, and sampler-path identifiers;
4. downloaded adapter/checkpoint archive content hashes;
5. the selection commitment and selected-checkpoint receipt;
6. endpoint introspection binding `base_model` and exact `model_path`;
7. provider-authenticated binding and explicit no-fallback evidence, if the provider can supply it;
8. an applicable behavioral canary challenge and response bound to the exact endpoint; and
9. exposure inventory and evidence that no prohibited fallback, historical adapter, or relabeling
   occurred.

Training is not authorized by this record. Once that predecessor exists, U8B may resume with a new
phase-one inventory and may request a compact, operation-specific provider authorization only for
evidence that cannot be established locally.

## Verification

The proof-first U8B suite passed `24/24`. The existing external-lineage and semantic-lineage suites
were also included in the bounded regression set. Ruff passed for the new implementation and tests.
Final review must continue to preserve the protected paths, zero-call/$0 status, and all false
authority flags.
