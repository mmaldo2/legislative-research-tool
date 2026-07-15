# U7r2 qualification status

Status: **U7 COMPLETE; executable contract qualified in DRAFT state.** This is not claim eligibility and does not authorize Round 6.

## Verdicts

- **Executable Round-6 experiment contract qualified:** YES, as a deterministic, fail-closed `draft` authority. The exact 381-row schedule, estimands, gates, exclusions, statistical units, pairing keys, analysis contracts, incident policy, spend policy, and claim state machine are frozen before governed execution.
- **r5gate1 recertification validly specified:** YES. It is a separately identified recertification component and cannot be post-hoc pooled or double-used as confirmatory Round-6 evidence.
- **Matched tool-surface factorial validly specified:** YES. Cells A-D freeze model/scaffold assignments, matched observation/tool surfaces, retry behavior, encoding, harness identity, and the descriptive A-B-C+D interaction.
- **Interleaved batching adopted safely:** YES, only as counterbalanced execution scheduling. Pairing and the preregistered instance-level analysis remain unchanged; cache and contamination boundaries are explicit.
- **U8 still required:** YES. External adapter lineage completeness is unresolved.
- **U9 still required:** YES. Independent reviewer approvals are unresolved.
- **Any provider or paid call during U7:** NO. Provider calls `0`; paid cost `$0`.
- **May claim-eligible Round 6 begin:** NO. U8 and U9 must complete first, and a later admission decision must explicitly authorize execution.

## Evidence

- root: `lab/qualification/registry/phase1_pairwise2_u7r2_draft.json`
- portable closure: `lab/qualification/portable/phase1_pairwise2_u7r2_delta.zip`
- evidence commit: `2c5474fc45118b283a0118c0c7bc06cebfbabcc1`
- root SHA-256: `28d5f01e607bf964ad7659e3b613db7a305260b6fecd58e67572a905993ece81`
- manifest SHA-256: `2a065426f343d29e27bdd782ab76931fc81e6b7b902064c51d219d2703e27605`
- delta SHA-256: `33c370e1cdf06b74d8cfbc1b0e28702956aba2e57a0db57da2278dee7e0e19ad`

Strict clean-clone verification result:

`verified U7 draft; blockers=('external_adapter_lineage_completeness_unverified', 'independent_reviewer_approvals_missing'); provider_calls=0; round6_execution_authorized=false`

The active U7 apparatus review reached READY after the production-driver first-row proof and subsequent P0-P2 corrections. That internal adversarial review is not, and is not represented as, the external independent approval required by U9.

The complete repository test result and its four diagnosed maintenance causes are recorded in `docs/plans/2026-07-15-u7r2-corrective-addendum.md`; the repository-wide suite is not claimed fully green.
