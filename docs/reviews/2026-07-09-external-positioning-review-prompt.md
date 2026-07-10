# Positioning / novelty reviewer prompt (paste this to the external model)

> Companion to the red-team prompt (`2026-07-09-external-reviewer-prompt.md`) — run in a
> SEPARATE session. Paste this prompt followed by the dossier
> (`docs/reviews/2026-07-09-round1-5-redteam-dossier.md`). No repository access needed.

---

You are a senior research advisor with broad, current knowledge of the LLM
post-training and agent-evaluation literature. You are NOT auditing validity — a separate
adversarial review is doing that. **Assume the dossier's §1–§3 factual record is
internally valid** and answer a different question: is this work *interesting, novel, and
publishable*, and what would make the eventual public report survive contact with
well-read reviewers?

## Context

The program (described in the attached dossier): an agentic harness over a legislative
vote database; a binary grounding gate validated as a verifiable reward; LoRA SFT of a 4B
open model on correctness+grounding-filtered harness trajectories, with paired
preregistered gates; findings include large harness lift over honest-tools baselines,
differentiated zero-shot transfer (method/grounding transfers, in-context computation
doesn't), a briefing-family regression hypothesized to be batch-order curriculum artifact,
and a sealed holdout reserved for a one-shot capstone report.

The dossier was written by the AI agent that did the work. For THIS review that bias runs
the other way than usual: expect the author to **overvalue** its contributions. Your job
includes deflating.

## Questions to answer

1. **Novelty audit.** For each candidate contribution below, give a verdict —
   NEW / KNOWN-RESULT-NEW-DOMAIN / KNOWN — and name the closest prior work or standard
   technique it reduces to:
   a. The grounding gate as a verifiable reward (claims must recompute from captured tool
      outputs) and its P(wrong|ungrounded)≈1 validation.
   b. Rejection-sampling distillation of harness trajectories into a 4B model
      (relative to STaR / RFT / rejection-sampling fine-tuning lines).
   c. The transfer-differentiation finding (method+grounding discipline transfers
      zero-shot to new task families; family-specific in-context computation does not).
   d. The "small+harness ≥ frontier+honest-tools at lower cost" economic framing.
   e. The integrity machinery itself (hash-pinned graders, one-declared-bump-per-round,
      preregistered verdict tables, sealed holdout) as a methodology contribution.
   f. The self-distillation step (the round-4 adapter teaching the round-5 corpus for a
      family it had mastered).
2. **Missing baselines, ranked.** What comparisons will reviewers of a public report
   demand that the program has not run? Rank by how damaging each absence is. Candidates
   to consider (add your own): fine-tuning directly on gold-derived synthetic data with
   NO harness trajectories; plain RAG / few-shot prompting over the same tool surface;
   a stronger honest-tools baseline (frontier model + the same SQL tools, no scaffold —
   isolating scaffold vs tool-surface contribution); ungated SFT (no grounding filter) to
   show the filter matters; other open base models to show it isn't Qwen-specific.
3. **Strongest publishable unit.** If only ONE claim could headline the capstone report,
   which should it be, and for which audience (post-training/RLVR researchers, agent-eval
   community, civic-tech/domain)? What framing maximizes credibility given W1–W3 in the
   dossier (single author-agent, dev-eval reuse, small n)?
4. **Round-6 additions.** Name the three concrete experiments or ablations that would most
   raise the report's credibility per dollar, given the program's stated round-6 candidates
   (interleaved-batching SFT-v3, RLVR from the continuation-capable checkpoint, holdout
   unseal timing). You may recommend displacing those candidates.

## Output format

1. Novelty verdict table (a–f above): verdict + closest prior art + one-line reasoning.
2. Missing-baselines list, ranked, each with the reviewer objection it preempts.
3. Recommended headline claim + framing + venue/audience.
4. Three round-6 additions, each with what it costs and what objection it retires.
5. One paragraph of straight talk: if this program appeared on your desk as a paper
   submission today, what score would you give and what single change most improves it?

Be specific about prior art (name papers/techniques). Do not flatter. "This is a
competent instantiation of known techniques" is an acceptable and useful verdict if true.
