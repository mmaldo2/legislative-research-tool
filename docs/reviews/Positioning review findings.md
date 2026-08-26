Bottom line: this is interesting as an unusually auditable case study, but it is not a new post-training method. Its best contribution is the empirical boundary between transferable agent discipline and non-transferable task computation. Today, I would not headline the economic or self-improvement claims.

## 1. Novelty verdicts

| Candidate contribution | Verdict | Closest prior art / standard technique | Reasoning |
|---|---|---|---|
| **a. Grounding gate as verifiable reward** | **KNOWN-RESULT-NEW-DOMAIN** | Executable and state-based verification in [τ-bench](https://arxiv.org/abs/2406.12045), [AppWorld](https://arxiv.org/abs/2407.18901), and [ToolSandbox](https://arxiv.org/abs/2408.04682); tool-mediated checking in [CRITIC](https://arxiv.org/abs/2305.11738); more recent verifiable process rewards in [VPR](https://arxiv.org/abs/2605.10325). | Recomputing claims from trace evidence is a domain-specific programmatic verifier, not a new reward paradigm. The near-perfect conditional association is useful legislative-domain validation, but on 36 hallucinations it should be reported as local predictive evidence—not “validation of grounding as a general reward.” |
| **b. Rejection-sampling distillation of harness trajectories** | **KNOWN** | [STaR](https://arxiv.org/abs/2203.14465), [ReST](https://arxiv.org/abs/2308.08998), Llama 2 rejection-sampling distillation, and agent-trajectory tuning in [FireAct](https://arxiv.org/abs/2310.05915). | Generate trajectories, retain successful ones under an automatic predicate, and SFT a smaller model on them is textbook rejection-sampling fine-tuning. Adding groundedness to the acceptance predicate is sensible data curation, not an algorithmic contribution. |
| **c. Method/grounding transfers; family-specific computation does not** | **KNOWN-RESULT-NEW-DOMAIN** | [Agent-FLAN](https://arxiv.org/abs/2403.12881) separates format-following from agent reasoning and finds different learning dynamics; [AgentTuning](https://arxiv.org/abs/2310.12823) studies transfer to unseen agent tasks; [SFT Memorizes, RL Generalizes](https://arxiv.org/abs/2501.17161) and later conditional analyses study SFT’s limited or conditional OOD transfer. | The broad phenomenon is anticipated, but the clean behavioral decomposition inside an auditable legislative tool environment is the most interesting result here. It remains one positive family versus two negative families, so it is evidence for a boundary—not a general law. |
| **d. “Small+harness ≥ frontier+honest-tools at lower cost”** | **KNOWN** | Small aligned models beating much larger untuned models in InstructGPT; cost/performance routing in [FrugalGPT](https://arxiv.org/abs/2305.05176); agent tuning in FireAct/AgentTuning; recent direct small-agent comparisons such as [Can Small Agent Collaboration Beat a Single Big LLM?](https://arxiv.org/abs/2601.11327). | This is a familiar systems-economics result. Here it is also confounded by unequal tool surfaces and asymmetric accounting. At most, claim a measured Pareto point for this workload, separating marginal inference cost from fully amortized development cost. |
| **e. Hash pins, declared bumps, preregistered tables, sealed holdout** | **KNOWN** | Registered Reports and preregistration; adaptive-evaluation work such as Dwork et al.’s [Reusable Holdout](https://pubmed.ncbi.nlm.nih.gov/26250683/) and Blum–Hardt’s [Ladder](https://arxiv.org/abs/1502.04585); agent-specific preregistration guidance now exists as well. | This is excellent laboratory hygiene and stronger than normal practice, but it composes established versioning, preregistration, incident logging, and holdout ideas. It supports credibility; it is not itself a methods contribution. |
| **f. Round-4 adapter teaching the round-5 corpus** | **KNOWN** | STaR/ReST, [Re-ReST](https://arxiv.org/abs/2406.01495), iterative agent self-training in [Agent-R](https://arxiv.org/abs/2501.11425), and the older “born-again” self-distillation family. | A trained policy generating accepted data for its successor is iterative self-training. It would become interesting only with a controlled result showing that this teacher source beats an external teacher, the base policy, and direct gold synthesis at matched cost and data volume. |

There is no defensible **NEW** label among a–f. That is not fatal: a careful, negative-boundary empirical paper can be more useful than another lightly renamed post-training algorithm.

## 2. Missing baselines, ranked

1. **Same domain-tool surface, no scaffold — for both small and frontier models.**  
   Give the models exactly the harness’s SQL/API capabilities but remove the method prompt, verify-retry loop, and privileged orchestration.  
   **Preempts:** “Your 92% versus 5% comparison measures access to the right database interface, not the scaffold.” This is the most damaging current confound.

2. **Direct gold-derived synthetic SFT, with no model-generated harness trajectories.**  
   Generate concise tool calls, computations, and answers directly from trusted SQL/templates; match training instances, tokens, and optimizer settings.  
   **Preempts:** “Because the task generator already has executable gold, the elaborate trajectory-harvesting loop may be an expensive way to manufacture ordinary supervised data.”

3. **Correctness-only versus correctness-plus-grounding corpus selection.**  
   Train on matched-count harness corpora with and without the grounding filter. Also report correctness, groundedness, and twin fabrication separately.  
   **Preempts:** “You showed that filtered SFT works, not that the grounding filter causes the gain.” Without this, the gate is merely an evaluation instrument.

4. **Independent training seeds.**  
   Not technically a baseline, but more important than trying another optimizer: at least three full runs per confirmatory training arm, with seed-level results rather than pooled rollout p-values.  
   **Preempts:** “Your claimed capability and regression may both be checkpoint luck.” The dossier already documents divergent single-seed curves.

5. **Full trajectories versus stripped supervision.**  
   Compare full reasoning/action/observation trajectories against final-answer-only data and, ideally, tool-call-plus-answer data.  
   **Preempts:** “The model learned answer schemas or tool syntax; the reasoning trajectory itself contributed nothing.”

6. **Strong few-shot/ReAct/RAG prompting on the matched domain-tool surface.**  
   Give the base model several successful demonstrations, tool documentation, and a reasonable generic ReAct loop, without fine-tuning.  
   **Preempts:** “The claimed training gain is available from ordinary in-context learning or competent tool prompting.”

7. **A second open-model family.**  
   Repeat only the decisive arms on a similarly sized Llama, Gemma, or comparable non-Qwen base.  
   **Preempts:** “This is a Qwen-specific tool-calling or tokenizer interaction.” Important for generality, but less urgent than causal controls.

8. **Deterministic non-LLM application baseline and full-cost accounting.**  
   Measure a family-specific SQL/report generator and distinguish marginal query cost, training cost, corpus-generation cost, infrastructure, and engineering amortization.  
   **Preempts:** “For templated questions over a structured database, why use an agent at all?” This will be especially important to civic-tech reviewers.

## 3. Recommended headline

> **Verified-trajectory SFT transfers agent discipline but not unseen task computation in an auditable legislative database environment.**

More precisely: training transferred tool-use method, evidence discipline, and refusal behavior to `party_at_vote`, while it did not create the family-specific set and pairwise computations required by `covoting` and `pairwise2`.

Frame it as:

- A **preregistered case study of transfer boundaries**, not a new distillation or RLVR algorithm.
- Evidence that “agent capability” is factorized: procedural behavior can transfer separately from the computation needed by a task family.
- A deliberately scoped result from one domain, one principal base model, and small evaluations.
- The briefing regression as an observed failure requiring an ablation—not as an established curriculum mechanism.
- The economic result as secondary descriptive evidence, after matched-tool and cost controls.

The best audience is the **agent-evaluation/post-training intersection**. With the proposed additions, ACL/EMNLP Findings or a strong COLM/ICLR agent-evaluation workshop is realistic. A main-track post-training paper would require broader models, seeds, tasks, and a direct SFT-versus-RLVR comparison. Civic tech is a useful application audience, but the deterministic-pipeline objection prevents that from being the primary scientific framing.

## 4. Three round-6 additions

1. **Matched tool-surface factorial**

   Run small and frontier models with:

   - generic tools;
   - raw domain tools, no scaffold;
   - method scaffold only;
   - method scaffold plus verify-retry.

   **Cost:** Low—one inference matrix, no training; roughly four arms per model at the existing `n × k=3` scale.  
   **Retires:** The central scaffold-versus-tool-access confound and clarifies which mechanism produces the lift.

2. **Preregistered corpus-causality matrix, with three seeds**

   Train matched-size arms on:

   - direct gold-derived synthetic demonstrations;
   - correctness-only harness trajectories;
   - correctness-plus-grounding trajectories in blocked order;
   - correctness-plus-grounding trajectories with randomized/interleaved batches.

   Hold examples, tokens, LoRA settings, checkpoint-selection rules, and evaluation budgets constant. Report the distribution across seeds.

   **Cost:** Moderate to high—approximately 12 LoRA runs plus gates, though still likely cheaper and much more informative than opening an RLVR branch.  
   **Retires:** Whether trajectories beat direct supervision, whether the grounding filter matters, whether the briefing regression is caused by batch order, and whether results survive training stochasticity.

   **Recommendation:** Displace round-6 RLVR with this matrix. RLVR currently adds a new algorithmic branch before the existing SFT claim has the controls needed to interpret it.

3. **One-shot confirmatory holdout evaluation**

   After the preceding arms, hypotheses, hashes, seed aggregation, exclusions, and report tables are frozen, evaluate every declared surviving arm in one batched holdout unseal. Have someone other than the author-agent independently rerun the grader or manually audit a stratified sample. If the sealed holdout is only 20–30 instances per family, preregister an untouched enlargement before accessing either set.

   **Cost:** Low compute, high irreversibility; several inference arms plus a few person-days of independent review.  
   **Retires:** Dev-eval reuse, much of the garden-of-forking-paths concern, and part of the author-monoculture concern.

Do not spend the holdout on selecting SFT-v3 or deciding whether RLVR “worked.” It should answer one frozen capstone question.

## 5. Straight talk

As a submission to a serious ML/NLP main track today, I would give it **4/10, weak reject**. The work is unusually conscientious and the transfer asymmetry is genuinely worth reporting, but the claimed mechanisms are underidentified: tool access is confounded with scaffolding, trajectory distillation is not compared with direct gold supervision, the grounding filter has no causal ablation, training has one seed, and all positive numbers remain on adaptively reused dev evaluation. The single change that would improve it most is a **preregistered, one-shot holdout confirmation of the causal training matrix across at least three seeds**. If that preserves the transfer asymmetry while gold-direct and correctness-only controls lose, the project becomes a credible empirical paper rather than a competent instantiation of known techniques.