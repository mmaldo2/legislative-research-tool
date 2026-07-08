# Round-5 follow-ups (discovered live)

- **asyncpg InterfaceError under PARALLEL tool calls** (found r5teach0, 2026-07-08): sonnet
  parallel-calls find_people for two-member prompts; the lab/agent-sdk dispatch path shares
  one AsyncSession across a turn's concurrent calls -> "another operation is in progress".
  Harmless here (sonnet retries sequentially; corpus keep unaffected: 100% outside
  by-design crossbody exclusions) but a REAL product bug: any parallel-tool-call client
  (MCP, production chat) can hit it. Fix post-run: session-per-tool-call in the solver
  dispatch (the MCP server already does this per CLAUDE.md). ~220 tracebacks in
  r5teach0.log are this, all recovered.
