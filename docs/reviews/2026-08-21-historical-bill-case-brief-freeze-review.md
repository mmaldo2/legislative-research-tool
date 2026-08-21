# Historical Bill Case Brief Freeze Review

Date: 2026-08-21

Family: `congress-118-historical-bill-case-brief-v1`

Verdict: **PASS — provider-free, frozen, run-ready, and still sealed**

## Canonical identities

| Artifact | SHA-256 or identity |
|---|---|
| Sponsorship foundation revision | `9bc0158c4ef18692c86ef4a77f2cfb570cb34137` |
| Migration head | `015_sponsorship_temporal` |
| Scientific manifest | `9f0aef7b86a98cc371ad14c7b280dec56d46a5814b22ad7e6494743eb08e9c40` |
| Source manifest | `bfaf35175c683d9ad1dead403f94edf3cdaed4fd7a7edb7c02bb213ba1f6950a` |
| Source input | `ebc22a5ebc7073a8c1aff1eec095dc4e3aa370ae9f0172631231bed85d713b77` |
| Portable construction pool | `3e2d6409636e516220f6e70ae3b35294238e77c27455a2ec3327ba6299dff12c` |
| Allocation report | `fd69beffb88fec61deef0fa829519553e0ed8e684e8412c1f9a708e4b58964c8` |
| Exposure genesis ledger | `364f878aadc7e866de1a9ec848ee2122f0b9f2e12b7e8fb16ccccfed56ab3157` |
| Canonical exposure-head registry | `660ce36b7eea33f9c775adb3d5b6d34ea81606d3e7f3671471540588005d1f87` |
| Qwen run-admission spec | `3237b199420932620dcdffe343a048aeee3d1045a9bdfd8c078e0a0b93ccd7c6` |

The scientific manifest uses `scientific-manifest-written-last` publication and
contains the exact path and byte digest for every construction, inventory,
source, gold/audit, prompt, response, tool, runtime, scorer, budget, and witness
member. Existing immutable members are adopted only when their bytes match; a
divergent member is never overwritten.

## Corpus and allocation evidence

- Pinned authority: 8 GovInfo BILLSTATUS archives and 1,324 official House and
  Senate roll-call XML files.
- Parsed authority: 19,312 bills, 315,920 admitted evidence records, 20,639
  logical source members, and 3 explicitly recorded candidate rejections.
- Feasibility census:
  - `early_sparse_record`: 6,049
  - `coalition_growth`: 6,355
  - `withdrawal_or_responsorship`: 567
  - `multi_step_without_rollcall`: 7,700
  - `bill_linked_rollcall`: 418
  - `late_or_terminal_state`: 298
- Operator rosters contain 24 unique eligible measures per archetype: 8 selected
  cases and 16 ordered substitutes.
- The global assignment contains 48 unique selected measures plus 12 globally
  unique reserves and passes single-replacement coverage.
- The runtime inventory has exactly 6 archetypes × 8 cases and 4 interleaved
  batches × 12 cases.

## Audit verdicts

- Independent gold audit: 48/48 valid; every case binds its cutoff-pruned source
  digest and independently reconstructed gold digest.
- Provider-free runtime witnesses: 48/48 valid. Every witness used the frozen
  three-tool registry once, produced trace-addressed observations, and passed
  factual, evidence, judgment, harness, and resource verdicts.
- Ordinary deterministic regeneration matched all 16 scientific artifact roles.
- Shuffled-enumeration regeneration produced a different enumeration digest but
  matched the same 16 canonical artifact roles and allocation digest.
- Provider-free preflight admitted the scientific, exposure, contract, source,
  gold, runtime, and scorer bindings without constructing a provider. All 48
  cases remained sealed.
- The exposure ledger and canonical head hashes were identical before and after
  preflight and both regeneration witnesses.

## Later Qwen probe

First prove the family is still sealed without a provider:

```powershell
.venv\Scripts\python.exe -m lab.eval_v2.successor_case_brief preflight --spec lab/eval_v2/specs/bill_case_brief_frozen_v1.json --no-provider
```

After Ollama is serving the model and endpoint pinned in the spec, start the
live pass explicitly:

```powershell
.venv\Scripts\python.exe -m lab.eval_v2.successor_case_brief run --spec lab/eval_v2/specs/bill_case_brief_frozen_v1.json --confirm-live-provider
```

The live command is intentionally irreversible at the case level: it appends a
claim before each provider invocation, never retries a claimed case as held out,
continues after model-owned misses, and stops before further claims on an
apparatus-owned failure.

## Limitations

- This freeze covers Congress 118 and only the pinned BILLSTATUS and official
  bill-linked roll-call authority enumerated by the source-input manifest.
- The model receives historical actions/status, sponsorship, and roll-call
  evidence only. Full text, summaries, subjects, current status, ambient search,
  filesystem, execution, web, subagent, gold, labels, and exposure controls are
  deliberately absent.
- Historical semantics are date-granular. Same-day cross-record-type ordering is
  not invented; cases that require it are ineligible.
- Crash safety is proven for the documented local-filesystem/process-crash
  contract, not arbitrary power-loss behavior or a distributed object store.
- ZIP container bytes may vary with compression metadata; the scientific source
  identity covers ordered logical member paths and their uncompressed bytes.
- No Qwen request was made during construction, audit, regeneration, preflight,
  or this review. Model performance is not evidence for or against harness
  validity and cannot change the frozen family.

## Verification record

The complete matrix was rerun from the published state:

| Gate | Result |
|---|---|
| Focused corpus/source | 21 passed |
| Source-builder custody and JSON round trip | 14 passed |
| Inventory and gold | 13 passed |
| Tools and runtime | 62 passed |
| Exposure regression | 157 passed |
| Full `tests/test_research_runtime tests/test_eval_v2` suite | 379 passed in 157.40s |
| Sponsorship-foundation regression set | 65 passed; 46 third-party deprecation warnings |
| Ruff lint | All checks passed |
| Ruff format | 59 files already formatted |
| Deterministic regeneration | 48 cases and all 16 roles matched |
| Shuffled-enumeration regeneration | 48 cases and all 16 roles matched |
| Provider-free freeze preflight | Valid; 48 still sealed; 0 submitted; provider not invoked |
| Publication/recovery and claim/outcome fault injection | Passed inside the full and focused suites |

The final exposure-head and genesis-ledger hashes still match the canonical
identities above after every provider-free witness.
