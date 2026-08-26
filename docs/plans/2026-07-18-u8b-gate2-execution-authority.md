# U8B Gate 2 top-up execution authority

Status: **AUTHORIZED BY USER / IMPLEMENTATION MUST PRECEDE AUTHORITY / NO PROVIDER CALLS**.

This append-only authority governs only the 162 identities in the verified Gate 1 v2
freeze. It permits the exact prompt, tool-visible legislative context, tool observations,
model interactions, and outputs needed for those identities to be sent to Anthropic and
Thinking Machines' Tinker service under a cumulative hard cap of **$60.00**. It authorizes
no training, checkpoint inference, canary call, Round 6 evaluation, U8C execution, identity
replacement, seed search, or post-outcome exclusion.

## Fixed schedule and policies

Archive order is execution order. The schedule contains 128 teacher episodes using the
historical `claude-sonnet-4-6` Agent SDK policy and 34 self-distillation episodes using the
registered `r4sft0-ep2` Tinker sampler. The prompts, task parameters, gold, graders, tool
surfaces, submit schemas, system prompts, scaffold, turns, timeouts, context and decoding
settings are the exact Gate 1 policy closure. An execution-time label is never sufficient:
the authority binds the implementation commit, conservative runtime dependency closure,
and installed bytes of Claude Agent SDK, Tinker, and tinker-cookbook.

The student tokenizer and renderer are not resolved from a model name at execution time.
The authority binds the exact already-cached `Qwen/Qwen3.5-4B` snapshot revision, the
aggregate hash of every file in that snapshot, the backend-tokenizer serialization, chat
template, special-token map, renderer name, and stop-token sequence. Loading uses the local
snapshot path with `local_files_only=true`; there is no Hugging Face network fallback.
`transformers` and `tokenizers` distribution bytes are pinned with the provider runtimes.

The 38 answerable pairwise rows receive prospective completeness certificates derived only
from the source snapshot already inside the Gate 1 archive. The reused certificate schema
has legacy fields named `u3_root_sha256`, `u4_root_sha256`, and `u4_manifest_sha256`; for
these Gate 2 certificates those fields bind, respectively, the Gate 1 successor-authority
record, freeze record, and selected-identity population. They do not assert new U3/U4
scientific authority. This explicit role mapping prevents weakening or bypassing the
corrected pairwise grounding requirement.

The paid runner does not query the live legislative database. Before the implementation
commit, it materializes a complete, canonically ordered compressed snapshot of all 13,848 vote
events and all 5,399,568 associated voter records, and checks every event identity against
the Gate 1 source universe.
Both provider arms use one deterministic in-memory dispatcher built from the nested Gate 1
source plus that committed event snapshot. The authority binds the snapshot path, row count,
and digest. The portable verifier independently reconstructs the dispatcher and requires every
persisted product-tool observation to replay byte-for-byte.

## Retry, incident, and spend contract

Application-level episode retries are zero. Failed identities are never replaced and a
different seed is never searched. Tinker client retry logic is disabled, and a guarded send
boundary permits exactly one provider send for each sampled turn. The Agent SDK is an opaque
multi-turn provider boundary: no application retry is permitted, its exact installed bytes
are pinned, and each episode is prospectively reserved and limited to $0.40 before launch.
This remaining opacity is recorded rather than falsely described as per-request receipt
visibility.

Tinker exposes no provider request identifier through the installed client. Its receipt is
therefore explicitly labeled local-only and contains the exact input token ids, sampled token
ids, stop reason, adapter path and registry-binding hash, sampling-parameter hash, and guarded
provider-send count. The Agent SDK receipt contains every served model id, SDK usage/cost
fields, and the hash of the full captured message stream; the opaque SDK episode is the unit of
reservation and cost disposition.

The ledger reserves worst-case cost before every visible Tinker sample call and before each
opaque Agent SDK episode. A dispatched call whose billing outcome is unknown retains its
full reservation. The runner stops before a call that could take cumulative known plus
unknown-reserved spend above $60.00. A mapper disagreement, recorded/no-answer contradiction,
identity or policy drift, missing receipt, malformed raw record, overlap failure, provider or
sandbox apparatus failure, or any other apparatus incident is durably recorded and stops the
run before the next identity. Model mistakes remain visible outcomes; they are not silently
excluded or replaced.

For the Tinker arm, the first provider turn that the frozen renderer marks malformed is an
apparatus incident and terminates Gate 2 immediately. The historical within-episode malformed
retry path is disabled for this gate; it cannot turn malformed output into an admissible row.

The append-only journal is canonical JSONL with a sequence number, previous-record hash, and
record hash on every fsync'd event. A reservation is journaled before dispatch. A response or
unknown-cost disposition is fsync'd before the in-memory ledger is mutated, so a crash cannot
erase a billed call and turn it into a retry. Resumption is forbidden if a reservation is
unresolved or if any provider activity lacks a durable raw episode. Pre-existing unrelated
data artifacts may remain untracked, but every tracked runtime byte must be clean and identical
to the authority commit immediately before dispatch; the dependency closure and installed
distribution bytes are reauthenticated at that boundary.

## Ordering and completion

The implementation, this document, and tests are committed first. The canonical execution
authority and prospective pairwise coverage artifact are generated afterward and committed
before any provider call. Paid execution must re-authenticate both commit order and every
bound byte immediately before dispatch.

After the scheduled calls, every trajectory is deterministically remapped and regraded from
raw interactions, the tool-ack-versus-persistence invariant and overlap contract are rerun,
and the exact final corpus is assembled only if all 162 rows satisfy the frozen contract.
The run closure binds every raw episode, receipt, cost event, regrade, row, token count, and
ordered final-corpus byte. Training remains a separate Gate 3 authorization.

The portable closure contains the committed authority, pairwise authority, Gate 1 freeze
record and archive, the committed complete tool snapshot, the complete pre-completion journal,
and the canonical run record. A
certified closure additionally contains the 162-row top-up corpus and manifest plus the three
pre-top-up corpora needed to reconstruct the 2,015-row final corpus byte-for-byte. The verifier
independently rebuilds the journal chain and spend ledger, reloads the exact 162 identities from
the nested freeze archive, recomputes every corrected regrade from raw trajectories, and then
reconstructs row counts, token counts, ordering, and corpus hashes. If even one row is a model
failure, the run remains visible as `EXECUTED/NOT_CERTIFIED` and no training corpus is emitted.
