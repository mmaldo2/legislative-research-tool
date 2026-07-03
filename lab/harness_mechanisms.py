"""Mechanism registry — THE autonomous loop's ONLY editable code surface (Round 3).

MODULE CONTRACT (the frame enforces the rest — see lab/harness_frame.py):
  - This file holds REGISTRY ENTRIES ONLY: mechanism factories and the pure functions they
    return. No frame logic, no guards, no budgets, no I/O, no imports of gold/instance machinery.
  - A factory is `factory(**params) -> fn` where `fn(template_id, args, observations) -> str | None`
    (None = accept; a string = reject with that feedback). Feedback must satisfy the frame's
    runtime leak-guard: per-field match/mismatch language + a retry license, NO digits, no
    forbidden method tokens — a violation fails open as a mechanism error.
  - Mechanisms may read ONLY their arguments. `observations` is the agent's own tool trajectory;
    evidence parsing goes through lab.grounding.records_from_trajectory (read-only import of the
    contract-hashed module — NEVER modify grounding.py). No inst.gold, no inst.params, ever.
  - sha256 of this file's bytes = manifest.module_hashes["harness_mechanisms.py"] AND every trace
    row's policy["mechanisms_module_hash"] — each candidate edit is committed (with its journal
    INTENT entry) BEFORE any evaluation, so every hash resolves to bytes forever.

Round-3 Phase 1 ships the registry EMPTY; mechanism #1 (pre_submit_grounding_check) lands in
Phase 2 with its test battery.
"""

from collections.abc import Callable

# name -> factory(**params) -> fn(template_id, args, observations) -> str | None
MECHANISM_REGISTRY: dict[str, Callable] = {}
