"""U8A zero-provider, pre-freeze development qualification runner.

The runner exercises writer -> persistence -> integrity manifest -> loader -> replay ->
health -> analyzer -> reporting -> development-only admission.  Its outputs are
permanently simulation-only and cannot authorize U8, claims, or Round 6.
"""

from __future__ import annotations

import argparse
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from .canaries import (
    MUTATION_EXPECTATIONS,
    REQUIRED_MUTATIONS,
    REQUIRED_SCENARIOS,
    SCENARIO_EXPECTATIONS,
)
from .canonical import canonical_json_bytes, sha256_digest
from .simulation_provenance import (
    LoadedSimulationEvidence,
    SimulationEvidenceError,
    SimulationModel,
    SimulationReplayResult,
    load_simulation_evidence,
    replay_simulation_case,
    write_simulation_evidence,
)

U8A_AUTHORITY_COMMIT = "14a72ba4261d1f3ef3d9f5ad7123eb2e549684e1"
_PROVENANCE = "deterministic_local_simulation"
_SHA256 = r"^[0-9a-f]{64}$"
_COMMIT = r"^[0-9a-f]{40}$"
_DEPENDENCY_PATHS = (
    "lab/qualification/canaries.py",
    "lab/qualification/canary_oracles.py",
    "lab/qualification/simulation_provenance.py",
    "lab/qualification/simulation_probes.py",
    "lab/qualification/u8a_development.py",
)


class U8ARepositoryStateError(RuntimeError):
    """The U8A run is dirty, uncommitted, or not bound to its implementation commit."""


class SimulationScenarioOutcome(SimulationModel):
    schema_version: Literal["u8a-development-scenario-outcome/v1"] = (
        "u8a-development-scenario-outcome/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    scenario: str
    expected_class: Literal["pass", "reject"]
    expected_reason: str
    observed_class: Literal["pass", "reject"]
    observed_reason: str
    replay_sha256: str = Field(pattern=_SHA256)
    matched: bool

    @model_validator(mode="after")
    def _exact_outcome(self) -> SimulationScenarioOutcome:
        if SCENARIO_EXPECTATIONS.get(self.scenario) != (
            self.expected_class,
            self.expected_reason,
        ):
            raise ValueError("scenario expectation differs from the canonical registry")
        if self.matched != (
            (self.observed_class, self.observed_reason)
            == (self.expected_class, self.expected_reason)
        ):
            raise ValueError("scenario match projection differs")
        return self


class SimulationMutationOutcome(SimulationModel):
    schema_version: Literal["u8a-development-mutation-outcome/v1"] = (
        "u8a-development-mutation-outcome/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    mutation: str
    expected_reason: str
    observed_reason: str
    control_replay_sha256: str = Field(pattern=_SHA256)
    mutant_replay_sha256: str = Field(pattern=_SHA256)
    control_passed: bool
    killed: bool

    @model_validator(mode="after")
    def _exact_outcome(self) -> SimulationMutationOutcome:
        if MUTATION_EXPECTATIONS.get(self.mutation) != self.expected_reason:
            raise ValueError("mutation expectation differs from the canonical registry")
        if self.killed != (self.control_passed and self.observed_reason == self.expected_reason):
            raise ValueError("mutation kill projection differs")
        return self


class U8AHealthArtifact(SimulationModel):
    schema_version: Literal["u8a-simulation-health/v1"] = "u8a-simulation-health/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    scenario_outcomes: tuple[SimulationScenarioOutcome, ...]
    mutation_outcomes: tuple[SimulationMutationOutcome, ...]
    replay_set_sha256: str = Field(pattern=_SHA256)
    lifecycle_order_verified: Literal[True] = True
    persisted_replay_agreement_verified: Literal[True] = True
    external_provider_calls: Literal[0] = 0
    external_cost_usd_micros: Literal[0] = 0
    health_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _exact_health(self) -> U8AHealthArtifact:
        if tuple(item.scenario for item in self.scenario_outcomes) != REQUIRED_SCENARIOS:
            raise ValueError("scenario health inventory differs")
        if tuple(item.mutation for item in self.mutation_outcomes) != REQUIRED_MUTATIONS:
            raise ValueError("mutation health inventory differs")
        payload = self.model_dump(mode="json", exclude={"health_sha256"})
        if self.health_sha256 != sha256_digest(payload):
            raise ValueError("simulation health digest differs")
        return self


class U8ADevelopmentAnalysis(SimulationModel):
    schema_version: Literal["u8a-development-analysis/v1"] = "u8a-development-analysis/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    health_sha256: str = Field(pattern=_SHA256)
    replay_set_sha256: str = Field(pattern=_SHA256)
    scenario_count: Literal[34] = 34
    matched_scenario_count: int = Field(ge=0, le=34)
    mutation_count: Literal[29] = 29
    killed_mutation_count: int = Field(ge=0, le=29)
    all_scenarios_matched: bool
    all_mutations_killed: bool
    development_qualification_passed: bool
    analysis_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _exact_analysis(self) -> U8ADevelopmentAnalysis:
        if self.all_scenarios_matched != (self.matched_scenario_count == 34):
            raise ValueError("scenario analysis projection differs")
        if self.all_mutations_killed != (self.killed_mutation_count == 29):
            raise ValueError("mutation analysis projection differs")
        if self.development_qualification_passed != (
            self.all_scenarios_matched and self.all_mutations_killed
        ):
            raise ValueError("development qualification projection differs")
        payload = self.model_dump(mode="json", exclude={"analysis_sha256"})
        if self.analysis_sha256 != sha256_digest(payload):
            raise ValueError("development analysis digest differs")
        return self


class U8ADevelopmentReport(SimulationModel):
    schema_version: Literal["u8a-development-simulation-report/v1"] = (
        "u8a-development-simulation-report/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    evidence_class: Literal["simulation_only"] = "simulation_only"
    profile_status: Literal["PRE-FREEZE"] = "PRE-FREEZE"
    use_class: Literal["DEVELOPMENT-ONLY"] = "DEVELOPMENT-ONLY"
    claim_status: Literal["NOT CLAIM-ELIGIBLE"] = "NOT CLAIM-ELIGIBLE"
    authority_commit_sha: str = Field(pattern=_COMMIT)
    implementation_commit_sha: str = Field(pattern=_COMMIT)
    manifest_sha256: str = Field(pattern=_SHA256)
    health_sha256: str = Field(pattern=_SHA256)
    analysis_sha256: str = Field(pattern=_SHA256)
    scenarios: tuple[SimulationScenarioOutcome, ...]
    mutations: tuple[SimulationMutationOutcome, ...]
    simulated_call_count: Literal[92] = 92
    external_provider_calls: Literal[0] = 0
    external_cost_usd: Literal[0.0] = 0.0
    development_qualification_passed: Literal[True] = True
    governed_u8_twice_run_satisfied: Literal[False] = False
    u8_status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    u8_complete: Literal[False] = False
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    report_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _exact_report(self) -> U8ADevelopmentReport:
        if tuple(item.scenario for item in self.scenarios) != REQUIRED_SCENARIOS or not all(
            item.matched for item in self.scenarios
        ):
            raise ValueError("report scenario inventory or outcomes differ")
        if tuple(item.mutation for item in self.mutations) != REQUIRED_MUTATIONS or not all(
            item.control_passed and item.killed for item in self.mutations
        ):
            raise ValueError("report mutation inventory or kills differ")
        payload = self.model_dump(mode="json", exclude={"report_sha256"})
        if self.report_sha256 != sha256_digest(payload):
            raise ValueError("development report digest differs")
        return self

    @classmethod
    def from_canonical_bytes(cls, payload: bytes) -> U8ADevelopmentReport:
        try:
            report = cls.model_validate_json(payload)
        except ValidationError as exc:
            raise ValueError("invalid U8A development report") from exc
        if canonical_json_bytes(report) != payload:
            raise ValueError("noncanonical U8A development report")
        return report


class U8ADevelopmentAdmission(SimulationModel):
    schema_version: Literal["u8a-development-admission/v1"] = "u8a-development-admission/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    evidence_class: Literal["simulation_only"] = "simulation_only"
    decision: Literal["safe_for_later_u8c_freeze_review"] = "safe_for_later_u8c_freeze_review"
    report_sha256: str = Field(pattern=_SHA256)
    development_qualification_passed: Literal[True] = True
    safe_to_freeze_in_u8c: Literal[True] = True
    production_evidence_permitted: Literal[False] = False
    governed_u8_outcome: Literal[False] = False
    external_provider_calls: Literal[0] = 0
    external_cost_usd: Literal[0.0] = 0.0
    u8_status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    remaining_blockers: tuple[Literal["U8B", "U8C"], Literal["U8B", "U8C"]] = (
        "U8B",
        "U8C",
    )
    admission_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _exact_admission(self) -> U8ADevelopmentAdmission:
        payload = self.model_dump(mode="json", exclude={"admission_sha256"})
        if self.admission_sha256 != sha256_digest(payload):
            raise ValueError("development admission digest differs")
        return self

    @classmethod
    def from_canonical_bytes(cls, payload: bytes) -> U8ADevelopmentAdmission:
        try:
            admission = cls.model_validate_json(payload)
        except ValidationError as exc:
            raise ValueError("invalid U8A development admission") from exc
        if canonical_json_bytes(admission) != payload:
            raise ValueError("noncanonical U8A development admission")
        return admission


@dataclass(frozen=True)
class U8ADevelopmentResult:
    loaded: LoadedSimulationEvidence
    replays: tuple[SimulationReplayResult, ...]
    health: U8AHealthArtifact
    analysis: U8ADevelopmentAnalysis
    report: U8ADevelopmentReport
    admission: U8ADevelopmentAdmission
    report_path: Path
    admission_path: Path


def _run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ("git", *args),
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def require_clean_bound_repository(repo: Path, implementation_commit_sha: str) -> None:
    """Require HEAD identity and a clean tracked tree; ignore user-owned untracked files."""

    repo = repo.resolve()
    head = _run_git(repo, "rev-parse", "HEAD")
    if head.returncode or head.stdout.strip() != implementation_commit_sha:
        raise U8ARepositoryStateError("repository HEAD is not the bound implementation commit")
    status = _run_git(repo, "status", "--short", "--untracked-files=no")
    if status.returncode:
        raise U8ARepositoryStateError("unable to authenticate tracked repository state")
    if status.stdout.strip():
        raise U8ARepositoryStateError("tracked repository is dirty")
    authority = _run_git(repo, "cat-file", "-e", f"{U8A_AUTHORITY_COMMIT}^{{commit}}")
    if authority.returncode:
        raise U8ARepositoryStateError("fixed U8A authority commit is unavailable")
    ancestor = _run_git(
        repo,
        "merge-base",
        "--is-ancestor",
        U8A_AUTHORITY_COMMIT,
        implementation_commit_sha,
    )
    if ancestor.returncode:
        raise U8ARepositoryStateError(
            "fixed U8A authority commit is not an ancestor of the implementation"
        )


def _bound_dependency_payloads(repo: Path, implementation_commit_sha: str) -> dict[str, bytes]:
    payloads: dict[str, bytes] = {}
    for path in _DEPENDENCY_PATHS:
        current = (repo / path).read_bytes()
        committed = subprocess.run(
            ("git", "show", f"{implementation_commit_sha}:{path}"),
            cwd=repo,
            check=False,
            capture_output=True,
        )
        if committed.returncode or committed.stdout != current:
            raise U8ARepositoryStateError(f"simulation dependency is unbound or dirty: {path}")
        payloads[path] = current
    return payloads


def health_check_simulation(
    replays: tuple[SimulationReplayResult, ...],
) -> U8AHealthArtifact:
    """Classify every replay from its observed facts, never from caller assertions."""

    scenario_replays = tuple(item for item in replays if item.case_kind == "scenario")
    if tuple(item.registry_id for item in scenario_replays) != REQUIRED_SCENARIOS:
        raise SimulationEvidenceError("scenario replay inventory differs")
    scenario_outcomes: list[SimulationScenarioOutcome] = []
    for replay in scenario_replays:
        expected_class, expected_reason = SCENARIO_EXPECTATIONS[replay.registry_id]
        scenario_outcomes.append(
            SimulationScenarioOutcome(
                scenario=replay.registry_id,
                expected_class=expected_class,
                expected_reason=expected_reason,
                observed_class=replay.observed_class,
                observed_reason=replay.observed_reason,
                replay_sha256=replay.replay_sha256,
                matched=(replay.observed_class, replay.observed_reason)
                == (expected_class, expected_reason),
            )
        )
    mutation_replays = tuple(item for item in replays if item.case_kind != "scenario")
    expected_pairs = tuple(
        (name, kind)
        for name in REQUIRED_MUTATIONS
        for kind in ("mutation_control", "mutation_candidate")
    )
    if tuple((item.registry_id, item.case_kind) for item in mutation_replays) != expected_pairs:
        raise SimulationEvidenceError("mutation replay inventory differs")
    mutation_outcomes: list[SimulationMutationOutcome] = []
    for index, mutation in enumerate(REQUIRED_MUTATIONS):
        control, mutant = mutation_replays[index * 2 : index * 2 + 2]
        control_passed = bool(
            control.observed_class == "pass" and control.observed_reason == "control_accepted"
        )
        killed = bool(
            mutant.observed_class == "reject"
            and mutant.observed_reason == MUTATION_EXPECTATIONS[mutation]
        )
        observed_reason = mutant.observed_reason if killed else "mutation_survived"
        mutation_outcomes.append(
            SimulationMutationOutcome(
                mutation=mutation,
                expected_reason=MUTATION_EXPECTATIONS[mutation],
                observed_reason=observed_reason,
                control_replay_sha256=control.replay_sha256,
                mutant_replay_sha256=mutant.replay_sha256,
                control_passed=control_passed,
                killed=control_passed and killed,
            )
        )
    replay_set_sha256 = sha256_digest(tuple(item.replay_sha256 for item in replays))
    base = {
        "schema_version": "u8a-simulation-health/v1",
        "provenance_kind": _PROVENANCE,
        "scenario_outcomes": tuple(scenario_outcomes),
        "mutation_outcomes": tuple(mutation_outcomes),
        "replay_set_sha256": replay_set_sha256,
        "lifecycle_order_verified": True,
        "persisted_replay_agreement_verified": True,
        "external_provider_calls": 0,
        "external_cost_usd_micros": 0,
    }
    return U8AHealthArtifact(**base, health_sha256=sha256_digest(base))


def analyze_u8a_development(health: U8AHealthArtifact) -> U8ADevelopmentAnalysis:
    matched = sum(item.matched for item in health.scenario_outcomes)
    killed = sum(item.control_passed and item.killed for item in health.mutation_outcomes)
    base = {
        "schema_version": "u8a-development-analysis/v1",
        "provenance_kind": _PROVENANCE,
        "health_sha256": health.health_sha256,
        "replay_set_sha256": health.replay_set_sha256,
        "scenario_count": 34,
        "matched_scenario_count": matched,
        "mutation_count": 29,
        "killed_mutation_count": killed,
        "all_scenarios_matched": matched == 34,
        "all_mutations_killed": killed == 29,
        "development_qualification_passed": matched == 34 and killed == 29,
    }
    analysis = U8ADevelopmentAnalysis(**base, analysis_sha256=sha256_digest(base))
    if not analysis.development_qualification_passed:
        raise SimulationEvidenceError("scenario mismatch or mutation survival blocks development")
    return analysis


def _report(
    loaded: LoadedSimulationEvidence,
    health: U8AHealthArtifact,
    analysis: U8ADevelopmentAnalysis,
    replays: tuple[SimulationReplayResult, ...],
) -> U8ADevelopmentReport:
    if analysis.health_sha256 != health.health_sha256:
        raise SimulationEvidenceError("analyzer and health artifacts disagree")
    base = {
        "schema_version": "u8a-development-simulation-report/v1",
        "provenance_kind": _PROVENANCE,
        "evidence_class": "simulation_only",
        "profile_status": "PRE-FREEZE",
        "use_class": "DEVELOPMENT-ONLY",
        "claim_status": "NOT CLAIM-ELIGIBLE",
        "authority_commit_sha": loaded.manifest.authority_commit_sha,
        "implementation_commit_sha": loaded.manifest.implementation_commit_sha,
        "manifest_sha256": loaded.manifest.manifest_sha256,
        "health_sha256": health.health_sha256,
        "analysis_sha256": analysis.analysis_sha256,
        "scenarios": health.scenario_outcomes,
        "mutations": health.mutation_outcomes,
        "simulated_call_count": sum(item.simulated_call_count for item in replays),
        "external_provider_calls": 0,
        "external_cost_usd": 0.0,
        "development_qualification_passed": True,
        "governed_u8_twice_run_satisfied": False,
        "u8_status": "DRAFT/BLOCKED",
        "u8_complete": False,
        "claim_eligible": False,
        "round6_execution_authorized": False,
    }
    return U8ADevelopmentReport(**base, report_sha256=sha256_digest(base))


def _admission(report: U8ADevelopmentReport) -> U8ADevelopmentAdmission:
    base = {
        "schema_version": "u8a-development-admission/v1",
        "provenance_kind": _PROVENANCE,
        "evidence_class": "simulation_only",
        "decision": "safe_for_later_u8c_freeze_review",
        "report_sha256": report.report_sha256,
        "development_qualification_passed": True,
        "safe_to_freeze_in_u8c": True,
        "production_evidence_permitted": False,
        "governed_u8_outcome": False,
        "external_provider_calls": 0,
        "external_cost_usd": 0.0,
        "u8_status": "DRAFT/BLOCKED",
        "claim_eligible": False,
        "round6_execution_authorized": False,
        "remaining_blockers": ("U8B", "U8C"),
    }
    return U8ADevelopmentAdmission(**base, admission_sha256=sha256_digest(base))


def qualify_u8a_development(
    output_dir: Path,
    *,
    implementation_commit_sha: str,
    repository_root: Path,
) -> U8ADevelopmentResult:
    """Run the complete deterministic development path without external calls."""

    repository_root = repository_root.resolve()
    require_clean_bound_repository(repository_root, implementation_commit_sha)
    dependency_payloads = _bound_dependency_payloads(repository_root, implementation_commit_sha)
    written = write_simulation_evidence(
        output_dir,
        authority_commit_sha=U8A_AUTHORITY_COMMIT,
        implementation_commit_sha=implementation_commit_sha,
        dependency_payloads=dependency_payloads,
    )
    loaded = load_simulation_evidence(
        written.manifest_path,
        dependency_root=repository_root,
    )
    replays = tuple(replay_simulation_case(case) for case in (*loaded.scenarios, *loaded.mutations))
    health = health_check_simulation(replays)
    analysis = analyze_u8a_development(health)
    report = _report(loaded, health, analysis, replays)
    admission = _admission(report)
    report_path = output_dir.resolve() / "u8a-development-report.json"
    admission_path = output_dir.resolve() / "u8a-development-admission.json"
    report_path.write_bytes(canonical_json_bytes(report))
    admission_path.write_bytes(canonical_json_bytes(admission))
    if U8ADevelopmentReport.from_canonical_bytes(report_path.read_bytes()) != report:
        raise SimulationEvidenceError("persisted development report differs")
    if U8ADevelopmentAdmission.from_canonical_bytes(admission_path.read_bytes()) != admission:
        raise SimulationEvidenceError("persisted development admission differs")
    return U8ADevelopmentResult(
        loaded=loaded,
        replays=replays,
        health=health,
        analysis=analysis,
        report=report,
        admission=admission,
        report_path=report_path,
        admission_path=admission_path,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--implementation-commit", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result = qualify_u8a_development(
        args.output_dir,
        implementation_commit_sha=args.implementation_commit,
        repository_root=args.repository_root,
    )
    print(
        canonical_json_bytes(
            {
                "report_sha256": result.report.report_sha256,
                "admission_sha256": result.admission.admission_sha256,
                "external_provider_calls": 0,
                "external_cost_usd": 0.0,
                "claim_eligible": False,
                "round6_execution_authorized": False,
            }
        ).decode("ascii")
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "SimulationMutationOutcome",
    "SimulationScenarioOutcome",
    "U8ADevelopmentAdmission",
    "U8ADevelopmentAnalysis",
    "U8ADevelopmentReport",
    "U8ADevelopmentResult",
    "U8AHealthArtifact",
    "U8ARepositoryStateError",
    "analyze_u8a_development",
    "health_check_simulation",
    "qualify_u8a_development",
    "require_clean_bound_repository",
]
