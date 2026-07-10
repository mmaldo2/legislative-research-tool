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

## Seam audit close-out (2026-07-09) — declared follow-ups (round 6+)
Fixed in-branch: H1 (resume cross-count), H2 (adapter_path in policy/manifest + registry
assert), H3 (export policy-vs-rows), M1 (solver allowlist), M2 (analysis twin classify),
M3 (corpus-runner sandbox preflight), M6/M8 (argv/registry binding), M9 (real-member twin
audit), L1 (explicit set-shape mechanism exemption), L2 (parser-reachability test), L4.
Declared open:
- **M4**: adapter-loadability preflight ($0 one-token sample) before run_matrix paid paths.
- **M5**: `max_spend_usd` is PER-CELL-REP (fresh SpendMeter per cell), not per-arm as
  runner comments claimed — comments corrected mentally, semantics redesign (shared arm
  meter) deferred; the cap still catches runaway single cells.
- **M7**: `_classify_agent_error` substring dispatch defaults unknown SDK phrasings to
  agent_infra (denominator-excluded) — pin phrasings + loud census note.
- **L3**: r5brief_run run_id-by-prefix routing → explicit ARMS field.
- **L5**: `_model_matches` duplication unpinned; twin cells invisible to lift_analysis
  summaries (manual-read only — fine while declared; add a twin summary channel).
- Set-shaped + event-keyed verify-retry support (mechanism-side) — carried from REV 5.2.
- Interleaved batching in load_corpus_datums (round-6 opener, user-directed).
- asyncpg session-per-tool-call product fix (from the InterfaceError races).

## REV 5.3 evaluator-seam correction (2026-07-10, external review) — round-6 intake
- **r5gate1 confirmatory gate** (the only route back to certification): repaired evaluator
  + analysis code committed pre-launch; fresh twin entities/events post-corpus-freeze with
  a structural no-overlap construction rule (reviewer F7: party twins reused training vote
  events + the Quillhorn construction); audit normalized prompts + entity/event components.
- **Grounding completeness channel = round-6's declared contract bump** (grounding.py is
  contract-hashed): full expected answer schema before grounded=1.0; training reward
  becomes correct ∧ complete ∧ fully grounded; tests for missing/extra fields, None,
  empty sets, partial-set claims (reviewer C2: a partial wrong answer grounds 1.0 today).
- **Interference is the norm** (REV 5.3 §6 finding 3): corrected r5cal0/r5gate0 show
  negative transfer and party trained<base — the interleaving experiment is now the
  central round-6 question, not a briefing remedy.
- Briefing n reconciliation: r5gate0 briefing files n=30 vs prereg-pinned n=20 (published
  0.70 was the n=20 basis; corrected regrade covers all 30).
- Round-3 docs correction: 0.35→0.90 instance-majority (p=0.0017); 0.35→0.80 is
  rollout-level only, label accordingly wherever cited.
