import pytest

from lab.experiments import r5gate1_run as gate
from lab.qualification.canonical import sha256_digest

SPEC = "s" * 64
SNAPSHOT = "f" * 64


def _intake():
    return {
        "schema_version": "round6-twin-intake/v1",
        "protocol": "REV 6.1 zero-cost fresh-twin intake",
        "run_id": "r6intake0",
        "no_model_sampling": True,
        "execution_mode": "qualification_only",
        "admission_digest": "a" * 64,
        "snapshot": "round6_twin_intake_instances.jsonl",
        "snapshot_sha256": SNAPSHOT,
        "templates": {
            name: {"candidate_signature_sha256": digest}
            for name, digest in gate.SIGNATURES.items()
        },
    }


def _claim(phase="primary", arm="base"):
    doc = {
        "schema_version": "licensed-claim/v1",
        "run_id": gate.RUN_ID,
        "experiment_spec_hash": SPEC,
        "execution_mode": "production",
        "claim_license": {
            "claim_id": f"{gate.RUN_ID}:{phase}:{arm}:stage",
            "text": "Licensed staged execution.",
            "inference_population": "Frozen r5gate1 population.",
            "phase": phase,
            "arm": arm,
            "run_id": gate.RUN_ID,
            "experiment_spec_hash": SPEC,
        },
        "source_analysis_sha256": "b" * 64,
        "claim_admission_digest": "c" * 64,
    }
    doc["claim_payload_sha256"] = sha256_digest(doc)
    return doc


def test_trained_primary_accepts_exact_intake_only():
    gate._validate_stage_artifacts(
        [_intake()], phase="primary", arm="trained", spec=SPEC, artifact_hashes={SNAPSHOT}
    )


def test_base_requires_authentic_exact_license():
    gate._validate_stage_artifacts(
        [_intake(), _claim()], phase="primary", arm="base", spec=SPEC,
        artifact_hashes={SNAPSHOT, "b" * 64},
    )
    with pytest.raises(RuntimeError, match="claim_license"):
        gate._validate_stage_artifacts(
            [_intake(), {"claim_license": _claim()["claim_license"]}],
            phase="primary", arm="base", spec=SPEC, artifact_hashes={SNAPSHOT},
        )


def test_plain_json_with_matching_templates_is_not_intake():
    forged = {"templates": _intake()["templates"]}
    with pytest.raises(RuntimeError, match="intake signatures"):
        gate._validate_stage_artifacts(
            [forged], phase="primary", arm="trained", spec=SPEC,
            artifact_hashes={SNAPSHOT},
        )
