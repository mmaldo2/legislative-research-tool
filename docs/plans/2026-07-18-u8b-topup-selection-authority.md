# U8B top-up identity and policy selection authority

Status: **PROSPECTIVE / NO TOP-UP IDENTITIES MATERIALIZED / NO EXTERNAL CALLS**.

This append-only authority governs the 162 missing training rows identified by the
verified U8B corrected corpus. It authorizes local source fingerprinting and exactly one
deterministic identity-freeze materialization after this authority is committed. It
authorizes no provider, model, Tinker, inference, or training call.

## Fixed support construction

- Seed: `20260718`.
- Source population: `split=dev`, `train_split=train`, `twin_design=legacy`.
- Existing Round-5 generators are invoked with support sizes: covoting 400,
  pairwise2 200, and party-at-vote 100.
- Required retained strata are exactly: covoting answerable 6, covoting cross-body
  empty 74, pairwise2 answerable 38, pairwise2 refusal 10, party control 20, party
  switcher 11, and party refusal 3.
- Candidate identity excludes the rollout seed/instance ID and is the SHA-256 of the
  canonical stratum, template, params, prompt, gold, grader, and refusal flag.
- Within each stratum, retain the required number of eligible candidates with the
  minimum canonical selection keys under algorithm `u8b-topup-hash-min/v1`.

## Overlap contract

Every candidate is reconstructed from generator fields. A self-reported overlap list is
never authority. Exact candidate ID, normalized prompt, semantic entity tuple,
pair-bound gold, ambiguity identity, fictional component, task-specific event identity,
and refusal-target identity overlap are hard vetoes against both the conservative prior
exposure index and the selected 11-case checkpoint set.

Selected-case supervised member IDs are also a hard veto. Prior-training member reuse is
not itself a veto: the party corpus intentionally contains multiple vote events for the
same small switcher roster. Prior-training duplication is instead excluded at the
instance/prompt/semantic/event axes. This distinction is fixed before materialization.

## Exact generation-policy closure

Covoting and pairwise2 retain the historical `claude-sonnet-4-6` Agent SDK policy;
party-at-vote retains the exact registered `r4sft0-ep2` sampler path and base model.
The authority binds the system prompt, teacher steering, scaffold, tool names, submit
schemas, sampling/timeout/context settings, adapter registry and source training record,
and every implementation file that can change generator, tool, grading, exporter, or
solver behavior. The future paid driver must reproduce this closure exactly and will
require its own committed admission record before calls.

## Verification and stop rules

The local database source fingerprint and complete source snapshot are bound. The selector
implementation is committed first; the authority is generated afterward and pins that exact
commit plus the repository's conservative runtime dependency closure. After the authority
commit, the builder may run once, archive the full support, decisions, selected identities,
source snapshot, and manifest, then deterministically rerun the generators and reconstruct
every decision and selected identity. Insufficient eligible support, source
drift, any selected-case overlap, any policy drift, or any byte mismatch is a hard stop;
there is no seed retry or replacement rule.

Provider calls, model calls, training calls, and actual external cost are all zero.
