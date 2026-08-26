"""Machine-readable U2 inventory of executable measurement side-effect boundaries."""

from __future__ import annotations

from dataclasses import dataclass

from .admission import AdmissionPurpose


@dataclass(frozen=True)
class SideEffectEntrypoint:
    module: str
    qualname: str
    purpose: AdmissionPurpose
    strategy: str


SIDE_EFFECT_ENTRYPOINTS = (
    SideEffectEntrypoint("lab.batch", "main", AdmissionPurpose.GENERATION, "complete_launch"),
    SideEffectEntrypoint("lab.harness", "run", AdmissionPurpose.GENERATION, "complete_launch"),
    SideEffectEntrypoint("lab.harness", "prepare_run", AdmissionPurpose.GENERATION, "direct"),
    SideEffectEntrypoint("lab.harness", "solve_grade_write", AdmissionPurpose.GENERATION, "direct"),
    SideEffectEntrypoint("lab.ablation", "run_matrix", AdmissionPurpose.PAID_EVALUATION, "direct"),
    SideEffectEntrypoint(
        "lab.solvers", "AgentSolver._asolve_messages", AdmissionPurpose.PAID_EVALUATION, "direct"
    ),
    SideEffectEntrypoint(
        "lab.solvers", "AgentSolver._asolve_sdk", AdmissionPurpose.PAID_EVALUATION, "direct"
    ),
    SideEffectEntrypoint(
        "lab.openmodel_driver",
        "OpenModelSolver._asolve",
        AdmissionPurpose.PAID_EVALUATION,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.experiments.teacher_corpus_run",
        "main",
        AdmissionPurpose.PAID_EVALUATION,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.experiments.round5_corpus_run",
        "main",
        AdmissionPurpose.PAID_EVALUATION,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.experiments.tinker_runs", "run_sft", AdmissionPurpose.TRAINING, "direct"
    ),
    SideEffectEntrypoint(
        "lab.experiments.r5sft_ep3_run", "main", AdmissionPurpose.TRAINING, "direct"
    ),
    SideEffectEntrypoint(
        "lab.experiments.sft_corpus",
        "export_corpus",
        AdmissionPurpose.TRAINING_EXPORT,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.experiments.lift_analysis",
        "analyze",
        AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.experiments.quote_discrimination_probe",
        "main",
        AdmissionPurpose.PAID_EVALUATION,
        "retired",
    ),
    SideEffectEntrypoint(
        "lab.experiments.r5gate1_analysis",
        "analyze_primary",
        AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.qualification.health",
        "main",
        AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.qualification.claim_reporting",
        "publish_claim",
        AdmissionPurpose.CLAIM_GENERATION,
        "retired",
    ),
    SideEffectEntrypoint(
        "lab.experiments.round6_twin_intake",
        "main",
        AdmissionPurpose.QUALIFICATION_EVIDENCE,
        "retired",
    ),
    SideEffectEntrypoint(
        "lab.experiments.structural_overlap_audit",
        "enforce_instance_overlap_gate",
        AdmissionPurpose.QUALIFICATION_EVIDENCE,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.qualification.diagnostic_reporting",
        "publish_json",
        AdmissionPurpose.QUALIFICATION_EVIDENCE,
        "direct",
    ),
    SideEffectEntrypoint(
        "lab.qualification.diagnostic_reporting",
        "publish_jsonl",
        AdmissionPurpose.QUALIFICATION_EVIDENCE,
        "direct",
    ),
)


INTERNAL_SIDE_EFFECT_MODULES = frozenset(
    {
        "lab.manifest",
        "lab.qualification.admission",
        "lab.qualification.build_u3_successor",
        "lab.qualification.build_u4",
        "lab.qualification.build_u4_successor",
        "lab.qualification.build_u5",
        "lab.qualification.build_u5_successor",
        "lab.qualification.build_u6",
        "lab.qualification.build_u6_successor",
        "lab.qualification.build_u7_experiment_contract",
        "lab.qualification.build_round6_u7r2_spec",
        "lab.qualification.cli",
        "lab.qualification.registry",
        "lab.qualification.round6_execution",
        "lab.qualification.source_snapshot",
        "lab.qualification.store",
        "lab.qualification.u5_successor",
        "lab.qualification.verify_u3_successor",
        "lab.qualification.verify_u4_successor",
        "lab.qualification.verify_u5_successor",
        "lab.qualification.verify_u6_successor",
        "lab.qualification.canary_support",
        "lab.qualification.candidate_creation_prereg",
        "lab.qualification.checkpoint_selection_preflight",
        "lab.qualification.corrected_corpus_preflight",
        "lab.qualification.u8b_authority_correction",
        "lab.qualification.u8b_candidate_readiness_v2",
        "lab.qualification.u8b_checkpoint_selection_finalize",
        "lab.qualification.u8b_corpus_authentication",
        "lab.qualification.u8b_corrected_corpus_regrade",
        "lab.qualification.u8b_finalization_authority",
        "lab.qualification.u8b_gate2_execution",
        "lab.qualification.u8b_gate2_runtime",
        "lab.qualification.u8b_party_selection_successor",
        "lab.qualification.u8b_party_training_stratum_correction",
        "lab.qualification.u8b_predecessor",
        "lab.qualification.u8b_preflight_finalization_blocker",
        "lab.qualification.u8b_preflight_readiness",
        "lab.qualification.u8b_selection_algorithm",
        "lab.qualification.u8b_selection_feasibility_authority",
        "lab.qualification.u8b_selection_recertification_v3",
        "lab.qualification.u8b_source_authority_correction",
        "lab.qualification.u8b_topup_selection",
        "lab.qualification.u8b_topup_selection_successor",
        "lab.qualification.u8b_v3_source_census_correction",
        "lab.qualification.u8b_v3_support_reconstruction_correction",
        "lab.qualification.u8b_v3_verifier_decoder_correction",
        "lab.trace",
        "src.services.chat_service",
    }
)
