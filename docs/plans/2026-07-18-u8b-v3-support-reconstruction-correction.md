# U8B v3 complete-support reconstruction correction (append-only)

An adversarial post-build review found that the v3 verifier checked every archived support
row but did not reconstruct the support universe. A consistently omitted eligible row could
therefore remain invisible, and fixed-family candidate construction was only self-consistent.

This correction binds the unchanged v3 artifact and decoder correction. Verification now
uses the complete bound source snapshot as a read-only cursor for the committed builder,
reconstructs the entire pre-veto candidate universe, and compares every candidate core and
exposure decision exactly. This also re-derives canonical fixed-family prompts, scopes,
stratum/template mappings, graders, refusal fields, gold, and IDs. No artifact, predicate,
selection, model outcome, or external cost changes.
