"""Pure readiness decision for the clean evaluation-core trial."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

REQUIRED_GATES = (
    "clean_boundary",
    "typed_outcomes",
    "task_quality",
    "full_population_feasibility",
    "inspect_execution",
    "offline_replay",
    "historical_comparison",
    "claude_boundary",
    "tinker_boundary",
    "credential_hygiene",
    "scope",
    "zero_spend",
)


@dataclass(frozen=True, slots=True)
class ReadinessDecision:
    status: Literal["READY_FOR_AUTHORIZED_SMOKE", "NOT_READY"]
    failed_gates: tuple[str, ...]

    @property
    def smoke_handoff_allowed(self) -> bool:
        return self.status == "READY_FOR_AUTHORIZED_SMOKE"


def assess_readiness(gates: Mapping[str, bool]) -> ReadinessDecision:
    missing = set(REQUIRED_GATES) - set(gates)
    extra = set(gates) - set(REQUIRED_GATES)
    if missing or extra:
        raise ValueError(
            f"readiness gate population differs: missing={sorted(missing)}, "
            f"extra={sorted(extra)}"
        )
    failed = tuple(name for name in REQUIRED_GATES if not gates[name])
    return ReadinessDecision(
        status="NOT_READY" if failed else "READY_FOR_AUTHORIZED_SMOKE",
        failed_gates=failed,
    )


__all__ = ["REQUIRED_GATES", "ReadinessDecision", "assess_readiness"]
