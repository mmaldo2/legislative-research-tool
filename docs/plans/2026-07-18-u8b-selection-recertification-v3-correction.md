# U8B selection recertification v3 — append-only correction

Status: **prospective correction authority; no v3 pool or model outcome exists**.

This document does not rewrite the v1 or v2 authorities or archives. It records that
the v2 selection finalized at commit `0c6c251` is **REJECTED/VERIFIER_FALSE_PASS**.
The rejection is about the certificate, not an observed model outcome.

## Validated v2 failures

The v2 certificate cannot support its claimed global selection proof because:

1. `PRE118_FAILURE_CENSUS_SQL` references `asof_party` in a CTE that did not select it,
   so the purportedly executable failure census raises `UndefinedColumn`.
2. The archive contains only the capped eligible pool. Its verifier therefore proves a
   hash minimum within retained rows, not within complete eligible support.
3. The frozen successor database census and cardinalities are not enforced before
   candidate materialization, and no canonical database/source fingerprint is bound.
4. Party candidates are under-validated: kind-to-stratum, congress, chamber, vote year,
   and source-row metadata are not all checked for exact agreement.
5. Candidate IDs and candidate-side overlap axes are trusted instead of re-derived from
   the authoritative prompt, parameters, gold, grader, and refusal fields.
6. The finalized record's selected-case summaries are not compared to archive contents.
7. Exposure source bindings and the complete exposure-index counts/hashes are discarded
   from the finalized record.
8. The portable manifest is weakly typed and the verifier compares only a subset of it.

## Frozen v3 repair

- The corrected pre-118 census SQL is executable and is hash-bound in the correction
  record. The defective v2 module remains immutable historical evidence.
- Before constructing any v3 candidate, a read-only `REPEATABLE READ` transaction must
  reproduce the exact frozen database snapshot: cardinalities and canonical hashes for
  the 117 House source rows, successor party facts, corrected pre-118 census, people
  universe, and vote-event universe. Any difference fails closed.
- The archive must contain the complete uncapped construction support and a decision for
  every support candidate, plus the capped pool, selected cases, and complete source
  snapshot. The verifier reconstructs support from the snapshot, compares it exactly,
  and proves that each cap is the prefix of globally eligible hash order.
- Candidate ID and every candidate-side exposure axis are re-derived. Stored values are
  assertions only; disagreement is fatal.
- Party candidates must match exact source metadata and the fixed control/switcher
  stratum mapping for Congress 119, House, cutoff 2026-06-24, transition year 2026.
- A strict typed manifest and finalized record must agree on all fields. Exposure source
  bindings, per-axis counts/hashes, record summaries, and all member hashes are checked.
- Mutation tests cover every v2 false-pass class. Expensive exposure-index construction
  may be shared by a module-scoped fixture, but mutation inputs and verification remain
  independent.

## Ordering and cost

The correction code, this document, its exact self-hashed preregistration record, and its
tests must be committed before materialization. Exactly one post-commit local build is
permitted. It is database-read-only and outcome-blind. Provider, model, and training calls
are prohibited; actual external cost is `$0.00`.
