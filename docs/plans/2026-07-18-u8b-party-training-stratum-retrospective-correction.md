# U8B Round-5 party training-stratum retrospective correction

Status: **RETROSPECTIVE/OBSERVED_BEFORE_COMMIT**. The stale-party defect and approximate
successor counts were observed before this authority was committed. This is not a
preregistration of those historical observations. It prospectively freezes the corrective
rule before any new top-up, training, candidate creation, or model outcome.

`people.party` is not an authority for represented party. For every answerable historical
party-at-vote row:

1. Gold is the unique party among represented-party spans covering the vote date. Missing
   or ambiguous coverage is excluded.
2. Terminal represented party is the unique party among spans whose `end_date` is maximal
   for that person. Missing or multiple parties at that maximal end date are excluded.
3. A switch-year has more than one distinct uniquely resolved as-of party among all of the
   person's votes in that calendar year.
4. `control` means as-of equals terminal. `switcher` means as-of differs from terminal and
   the vote is in a switch-year. All remaining answerable rows are excluded.

Targets remain 200 control, 200 switcher, and 100 refusal. Refusals and every non-party
row are preserved exactly. Output counts are deliberately not frozen in this authority;
the successor build must derive and audit them from the bound database snapshot.

The previous corpus remains a conservative exposure superset, so the immutable U8B v3
selection remains valid. Any future top-up must be generated under a prospective selection
veto and then re-audited. No provider, model, training, top-up, or candidate call is allowed.
