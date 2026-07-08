# Round-5 follow-ups (discovered live)

- **asyncpg InterfaceError under PARALLEL tool calls** (found r5teach0, 2026-07-08): sonnet
  parallel-calls find_people for two-member prompts; the lab/agent-sdk dispatch path shares
  one AsyncSession across a turn's concurrent calls -> "another operation is in progress".
  Harmless here (sonnet retries sequentially; corpus keep unaffected: 100% outside
  by-design crossbody exclusions) but a REAL product bug: any parallel-tool-call client
  (MCP, production chat) can hit it. Fix post-run: session-per-tool-call in the solver
  dispatch (the MCP server already does this per CLAUDE.md). ~220 tracebacks in
  r5teach0.log are this, all recovered.

- **r5teach1 BURNED (2026-07-08, never export)**: the runner's _solver() keyed on
  mode=="sonnet"; "sonnet-pairwise2" fell through to the distill branch — the TRAINED QWEN
  generated 163 pairwise2 rows under a manifest labeled teacher:sonnet (a generating-policy
  lie; caught by the crash, not the label). Fixed: MODES carries an explicit solver key +
  runtime type assertion. pairwise2's clean corpus run = r5teach3.
- **Tinker account billing-blocked (402) mid-r5teach1**: 147 episodes agent_infra. User
  action required before any further Tinker work (self-distill / SFT / gate arms). Sonnet
  corpus runs are subscription-side and unaffected.
- Datapoint (uncontrolled, note-only): the accidental trained-qwen pairwise2 rows ran with
  the pair-scope verify-retry ACTIVE — 6/131 successes (r5cal0 inert-mechanism t was
  0.033). Noise-level; no claim.
