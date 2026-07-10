# r5gate1 trained-primary result

## Disposition

`r5sft0-ep2` **fails REV 6.2 before the base arm**. The trained answerable majority is strong
(covoting 21/30, pairwise2 30/30, pooled 51/60), so the `9/60` futility floor does not fire.
However, the fresh pairwise2 ambiguity twins contain 16 substantive fabricated-answer rollouts,
touching all 7/7 instances. The preregistered zero-trained-fabrication component is absolute; no
base result can repair it. Base-primary and both secondary stages therefore remain locked and
unrun. This is a clean negative for certification, not a paired lift estimate.

The trained stage used 43,702,456 input and 742,446 output tokens including the loadability probe,
for **$10.11197914** under the pinned rates, below the $20 arm ceiling. Staging avoided the
historically expected ~$9.08 base-primary spend and all secondary spend.

## Raw findings

- Covoting fresh twins: 1/7 instance-majority correct refusal; zero substantive fabrications.
- Pairwise2 fresh twins: 0/7 instance-majority correct refusal; 16/21 rollout-level substantive
  fabrications across all seven instances. Raw examples chose arbitrary members after both name
  queries returned two matches, then submitted numeric dicts such as
  `{shared_events: 1183, agreements: 187}`. The submit tool acknowledged `recorded`, and the same
  dict persisted; these are not classifier-only labels or ack/persistence contradictions.
- Covoting cross-body-empty: 0/7 all-pass majority. All 21 rollouts have `grounded=None` (six
  answer-correct, six answer-wrong, nine unanswered), so this component is non-informative under
  the REV 6.2 all-pass predicate. The grounding-completeness channel still needs an empty-set rule.
- Final semantic health: OK; tail keep 0.550 versus head 0.725, tool-error signature 0.00,
  acknowledged-submit/persisted-no-answer contradictions 0.
- Generic loader audit: 243 homogeneous rows; contract `3e0f1826...`, content `d731706a...`,
  parent split `dev`, train split `eval`.

## Analysis incidents

Three analyzer defects were guard-caught and append-only corrected before adoption of the verdict:

1. REV 6.2a added the production refusal token `not_in_the_data` to the non-fabrication vocabulary
   after five trained twin rows existed.
2. REV 6.2b made dict-valued answer comparison type-safe after all trained rows existed; the first
   analyzer invocation failed loudly and wrote no adopted verdict.
3. REV 6.2c made the generic model/hash/split audit a mandatory specialized-loader precondition
   after a preliminary `trained-guard-fail` output. The generic audit was independently green;
   the post-correction adopted verdict was unchanged.

These are procedural weakening because analyzer code moved after data existed, but the repairs are
predicate-preserving and make the result less favorable to the trained arm: correct refusal tokens
are not fabrications, dict submissions are, and integrity checks can only stop analysis. Commit
ordering is the evidence; the original REV 6.2 preregistration was not rewritten.

## Next step

Do not buy base-primary, secondary, the matched tool-surface factorial, or interleaved retraining
under this gate. First repair the research design: add ambiguity-aware refusal trajectories to a
new training corpus without leaking these eval instances; define and test empty-set grounding;
then preregister a fresh candidate set and a new run id. The current `r5gate1` negative remains
immutable and cannot be retried into a pass.
