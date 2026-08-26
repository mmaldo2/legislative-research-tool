# U8B corrected-corpus reconstruction method

Status: **frozen preflight method; execution fails closed before row reconstruction unless every
raw source and row binding is authenticated by pre-existing authority**

Authority commit: `213a272385b4225b1042e9a1c0976d65a040d356`
Authority record: `8f476ae96a5d743d98d3e3bcb81348beba2fedd0eb57931ad5a1f6c632e22014`

## Ordering

This method is frozen before its deterministic preflight result is generated. It authorizes no
teacher call, shortfall generation, training, inference, or candidate creation.

## Source-authentication gate

Before parsing or grading any row, require every intended Round-5 raw trajectory file and its
message-stream sidecar to have a pre-existing committed SHA-256 authority. Require a committed
per-row binding among raw trace bytes, repetition identity, message stream, generating policy,
and source file. A hash first computed during this preflight is a post-hoc local observation, not
authentication. Derived corpus hashes and aggregate manifests do not authenticate rejected raw
rows. Missing, changed, or unauthenticated sources stop reconstruction before any retained or
rejected corrected row is emitted.

## Deterministic row procedure after the gate

If and only if the source-authentication gate passes, process canonical raw bytes in frozen
source order and row order. For each row:

1. Reconstruct the native submitted answer from the message stream using strict booleans and the
   current answer mapping.
2. Require exactly one canonical persisted answer and consistency between acknowledgement and
   persisted submission.
3. Apply family-specific ambiguity-twin/refusal rules, the corrected grader, and full grounding
   completeness.
4. Re-derive the committed development/train split salts; reject holdout, mixed-pair, or split
   violations.
5. Apply complete exposure and structural-overlap checks across instance, member/entity, event,
   ordered tuple, canonical pair, template parameters, normalized prompt, supervised target,
   ambiguity candidate set, source identity, and normalized content.
6. Bind each retained row to its original generating policy and authenticated raw source; reject
   every apparatus inconsistency, invalid submission, grading failure, grounding gap, exposure,
   or duplicate with one exact reason.

Never silently change teachers, task families, objective, split salts, batching, or interleaving.
Targets remain those in the original authority unless an existing explicit authority supersedes
them. The pairwise authority conflict—300 answerables preregistered versus a later 326-row
"complete" execution record containing 262 answerables and 64 twins—must remain unresolved until
an authority interpretation is supplied.

## Output contract

A successful future result must include exact source hashes, row counts, per-reason rejection
counts, duplicate groups, overlap findings, retained output hashes, family/stratum targets,
shortfalls, and future regeneration policy. Until the source gate passes, corrected retained,
rejected, output, and shortfall counts are `null`; legacy 1,224/324 accounting may be reported
only as historical and never as a corrected outcome.
