# Bill case-brief corpus readiness

Date: 2026-08-20

## Decision

Use the United States 118th Congress (`us/us-118`) as the single jurisdiction/session for the
first frozen historical bill case-brief task family.

The selection is generated, not hand-picked. `lab/eval_v2/bill_case_brief_corpus.py` profiles every
jurisdiction/session in the local corpus, rejects slices with fewer than 48 core-supported bills,
48 bill-linked votes, or 48 bills with authoritative temporal cosponsors, and then applies stable
tie-breakers. The checked-in profile binds the decision to the ordered eligible bill IDs.

Artifact: `lab/eval_v2/fixtures/bill_case_brief_corpus_profile_v1.json`

- Profile SHA-256: `d6e425fe0cc5becfc2e82245b08d321f5dbd505f05838258c808de7c82c40ffe`
- Eligible bills: 19,315
- Ordered bill-ID SHA-256: `5001bdb7486c997fc50806dbb775c69cc4a77dc8949b17abd2c2775bf6be67fc`
- Core-supported bills: 19,312
- Bills with authoritative temporal cosponsors: 15,659
- Bills with bill-linked roll calls: 531

Congress 118 is stronger than Congress 117 on core-supported volume (19,312 versus 17,817) and is
the only historical slice currently backfilled with temporal cosponsorship. Congress 119 has
11,833 bills with text, but only 62 core-supported bills; it is an active, incompletely enriched
session and is therefore unsuitable for this historical freeze. Full bill text remains outside the
first case-brief family.

Federal rows whose identifiers are not an uppercase measure type followed by a number are excluded
from eligible profiling. This prevents malformed legacy records from silently entering the freeze.

## Temporal sponsorship contract

The `sponsorships` table now stores nullable, source-backed fields:

- `sponsorship_date`
- `sponsorship_withdrawn_date`
- `is_original_cosponsor`
- `source_name`, `source_url`, and `source_retrieved_at`
- `episode`, allowing withdrawal and later re-sponsorship by the same member

No date is derived from introduction dates or other nearby events. A source that does not provide a
date remains null. Non-federal ingestion therefore remains valid without pretending that all
jurisdictions have the same source semantics.

Congress.gov documents `sponsorshipDate`, `isOriginalCosponsor`, and
`sponsorshipWithdrawnDate` at the cosponsors endpoint. The backfill uses the corresponding official
GovInfo BILLSTATUS bulk archives and records each archive URL, byte count, and SHA-256.

Artifact: `lab/eval_v2/fixtures/federal_sponsorship_temporal_backfill_118_v1.json`

- Report SHA-256: `9cf303ca7b55ac2c78547d51dbd9bd656acbb6af6e04bd84bacd1b438c8c9931`
- Eligible cosponsor episodes: 206,519
- Dated and provenance-backed episodes: 206,519 (100%)
- Withdrawal episodes: 584
- Invalid withdrawal-before-sponsorship chronology: 0
- Exact duplicate source records collapsed: 1
- Ineligible legacy rows retained for diagnosis: one malformed bill and 553 undated cosponsor rows

The backfill performs an authoritative per-bill replacement for the requested Congress. This was
necessary because the prior recursive XML path could collect sponsor data from nested related-bill
records. Direct-child extraction and a regression test now prevent that contamination. Distinct
episodes are preserved; for example, a member who withdrew and later rejoined is not flattened into
one ambiguous row. Existing entity-level sponsor lists continue to return one row per person and
classification, while the bill detail API exposes every episode separately as
`sponsorship_history`. Sponsor-filter pagination and person statistics count distinct bills rather
than episode rows.

## Reproduction

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m scripts.backfill_sponsorship_dates `
  --congress 118 `
  --output lab/eval_v2/fixtures/federal_sponsorship_temporal_backfill_118_v1.json
.venv\Scripts\python.exe -m lab.eval_v2.bill_case_brief_corpus `
  --output lab/eval_v2/fixtures/bill_case_brief_corpus_profile_v1.json
```

The backfill is idempotent; the final report was produced by a second successful run over the
already repaired rows. It validates all eight official archives before writing, makes every database
change in one transaction, and commits only after the full authoritative-coverage verifier passes.
Partial type selections are intentionally rejected by the canonical report command.

## Deployment and rollback

This migration changes the sponsorship uniqueness contract, so ingestion writers must be quiesced
before migration `015` is applied. Deploy the episode-aware writer before resuming ingestion; do not
run an older writer against the new schema. Take a sponsorship-table backup before the migration,
then run the full canonical backfill and reproduce the exact coverage checks above.

Downgrade is not a routine rollback path once temporal history exists. Migration `015` fails closed
if any `episode > 0` row exists instead of silently deleting re-sponsorship history. Recovery after
that point should restore the pre-migration backup or explicitly archive and reconcile episode data.

## Boundary for the next task-family design

This work establishes the source and temporal substrate only. It does not select the 48 evaluation
cases, define the `LegislativeCaseBrief` response schema, add cutoff-aware tools, generate gold, or
expose heldout candidates. Those remain the next task-family design and implementation steps.
