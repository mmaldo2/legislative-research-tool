"""Bounded one-row recovery for the apparatus-censored U8B Gate 2 position."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .store import atomic_write_new
from .u8b_gate2_active import ScientificProtocol

PRIMARY_RUN_ROOT = Path("lab/qualification/runs/u8b_gate2_active_primary_v1")
REPLACEMENT_RUN_ROOT = Path("lab/qualification/runs/u8b_gate2_active_replacement_v1")
RECOVERY_POSITION = 80
RECOVERY_CANDIDATE_ID = (
    "2ef32b5986eca017a0f7d92cfc5f6782d85384e91055cade8d157ceba4e078b5"
)
RECOVERY_ROUTE = "claude"
RECOVERY_MODEL = "claude-sonnet-4-6"
RECOVERY_MAXIMUM_DEBIT_USD = "0.80"


def recovery_replacement_protocol(primary: ScientificProtocol) -> ScientificProtocol:
    """Build the exact one-row protocol fixed by the pre-result recovery decision."""

    source = primary.schedule[RECOVERY_POSITION]
    if (
        source.candidate_id != RECOVERY_CANDIDATE_ID
        or source.route != RECOVERY_ROUTE
        or source.model != RECOVERY_MODEL
        or source.adapter_id is not None
        or source.maximum_debit_usd != RECOVERY_MAXIMUM_DEBIT_USD
    ):
        raise RuntimeError("primary position 80 differs from the bounded recovery decision")
    replacement = source.model_copy(update={"position": 0})
    candidate_ids = (replacement.candidate_id,)
    return ScientificProtocol.create(
        schedule=(replacement,),
        candidate_set_sha256=sha256_digest(candidate_ids),
        provider_policy_sha256=primary.provider_policy_sha256,
        tool_surface_sha256=primary.tool_surface_sha256,
        grader_sha256=primary.grader_sha256,
        analysis_sha256=sha256_digest(
            {
                "kind": "apparatus_censored_single_replacement",
                "certifying_alone": False,
                "source_protocol_sha256": primary.record_sha256,
                "source_position": RECOVERY_POSITION,
                "candidate_id": replacement.candidate_id,
            }
        ),
        exposure_sha256=primary.exposure_sha256,
        required_transmission_categories=primary.required_transmission_categories,
    )


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise RuntimeError(f"{path.name} is not a JSON object")
    return value


def _validate_manifest_digest(manifest: dict[str, Any], *, label: str) -> None:
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    if manifest.get("manifest_sha256") != sha256_digest(body):
        raise RuntimeError(f"{label} manifest digest differs")


def validate_recovery_source(
    repo: Path,
    primary: ScientificProtocol,
    *,
    primary_root: Path | None = None,
) -> dict[str, Any]:
    """Prove that the committed primary has exactly the preregistered recoverable hole."""

    repo = repo.resolve()
    root = primary_root or (repo / PRIMARY_RUN_ROOT)
    if not root.is_absolute():
        root = repo / root
    persisted_protocol = ScientificProtocol.model_validate_json(
        (root / "protocol.json").read_bytes()
    )
    if persisted_protocol != primary:
        raise RuntimeError("recovery source uses a different primary protocol")

    manifest = _load_json(root / "manifest.json")
    _validate_manifest_digest(manifest, label="primary")
    if manifest.get("protocol_sha256") != primary.record_sha256:
        raise RuntimeError("primary manifest names a different protocol")
    positions = manifest.get("positions")
    if not isinstance(positions, list) or len(positions) != primary.fixed_denominator:
        raise RuntimeError("primary manifest does not contain the fixed schedule")
    if [item.get("position") for item in positions] != list(range(primary.fixed_denominator)):
        raise RuntimeError("primary manifest positions differ from the fixed schedule")
    unknown = [
        item["position"]
        for item in positions
        if isinstance(item.get("outcome"), dict)
        and item["outcome"].get("kind") == "unknown_dispatch"
    ]
    if unknown != [RECOVERY_POSITION]:
        raise RuntimeError("primary manifest does not have exactly the recoverable position")
    incident = positions[RECOVERY_POSITION]
    if (
        incident.get("candidate_id") != RECOVERY_CANDIDATE_ID
        or incident.get("status") != "completed"
        or incident.get("raw_sha256") is not None
        or incident.get("correct") is not None
        or incident.get("outcome", {}).get("code")
        != "dispatch_intent_without_durable_output"
    ):
        raise RuntimeError("primary position 80 is not the preregistered apparatus censoring")
    if (root / "raw" / "0080.json").exists():
        raise RuntimeError("primary position 80 unexpectedly has durable raw evidence")

    decision = _load_json(root / "bounded_recovery.json")
    timing = decision.get("decision_timing", {})
    policy = decision.get("recovery_policy", {})
    financial = decision.get("financial_bounds", {})
    if (
        timing.get("aggregate_results_consulted") is not False
        or timing.get("made_before_paid_continuation") is not True
        or decision.get("incident", {}).get("position") != RECOVERY_POSITION
        or decision.get("incident", {}).get("candidate_id") != RECOVERY_CANDIDATE_ID
        or policy.get("replacement_attempts") != 1
        or policy.get("replacement_candidate_id") != RECOVERY_CANDIDATE_ID
        or policy.get("replacement_route") != RECOVERY_ROUTE
        or policy.get("replacement_model") != RECOVERY_MODEL
        or policy.get("additional_retries_or_replacements") != 0
        or financial.get("maximum_replacement_reservation_usd")
        != RECOVERY_MAXIMUM_DEBIT_USD
    ):
        raise RuntimeError("bounded recovery decision differs from the permitted replacement")
    return {
        "position": RECOVERY_POSITION,
        "candidate_id": RECOVERY_CANDIDATE_ID,
        "primary_manifest_sha256": manifest["manifest_sha256"],
        "primary_correct_positions": sum(item.get("correct") is True for item in positions),
    }


def build_recovery_closure(
    repo: Path,
    *,
    primary_root: Path | None = None,
    replacement_root: Path | None = None,
) -> dict[str, Any]:
    """Combine the primary and one replacement without rewriting either run."""

    repo = repo.resolve()
    primary_path = primary_root or (repo / PRIMARY_RUN_ROOT)
    replacement_path = replacement_root or (repo / REPLACEMENT_RUN_ROOT)
    if not primary_path.is_absolute():
        primary_path = repo / primary_path
    if not replacement_path.is_absolute():
        replacement_path = repo / replacement_path

    primary = ScientificProtocol.model_validate_json(
        (primary_path / "protocol.json").read_bytes()
    )
    source = validate_recovery_source(repo, primary, primary_root=primary_path)
    expected_replacement = recovery_replacement_protocol(primary)
    persisted_replacement = ScientificProtocol.model_validate_json(
        (replacement_path / "protocol.json").read_bytes()
    )
    if persisted_replacement != expected_replacement:
        raise RuntimeError("replacement run uses a different one-row protocol")

    replacement_manifest = _load_json(replacement_path / "manifest.json")
    _validate_manifest_digest(replacement_manifest, label="replacement")
    if replacement_manifest.get("protocol_sha256") != expected_replacement.record_sha256:
        raise RuntimeError("replacement manifest names a different protocol")
    replacement_positions = replacement_manifest.get("positions")
    if not isinstance(replacement_positions, list) or len(replacement_positions) != 1:
        raise RuntimeError("replacement manifest must contain exactly one position")
    result = replacement_positions[0]
    if (
        result.get("position") != 0
        or result.get("candidate_id") != RECOVERY_CANDIDATE_ID
        or result.get("status") != "completed"
        or result.get("raw_sha256") is None
        or not isinstance(result.get("outcome"), dict)
        or result["outcome"].get("kind") == "unknown_dispatch"
        or not isinstance(result.get("correct"), bool)
    ):
        raise RuntimeError("replacement result is incomplete or apparatus-unknown")
    raw_path = replacement_path / "raw" / "0000.json"
    if not raw_path.exists() or sha256_bytes(raw_path.read_bytes()) != result["raw_sha256"]:
        raise RuntimeError("replacement raw evidence differs from its manifest")

    body = {
        "schema_version": "u8b-gate2-recovery-closure/v1",
        "primary_manifest_sha256": source["primary_manifest_sha256"],
        "replacement_manifest_sha256": replacement_manifest["manifest_sha256"],
        "recovered_position": RECOVERY_POSITION,
        "replacement_candidate_id": RECOVERY_CANDIDATE_ID,
        "effective_positions": primary.fixed_denominator,
        "effective_correct_positions": source["primary_correct_positions"]
        + int(result["correct"] is True),
        "effective_unknown_positions": [],
        "certifying": True,
        "scientific_outputs_published": True,
        "replacement_result": {
            "candidate_id": result["candidate_id"],
            "raw_sha256": result["raw_sha256"],
            "outcome": result["outcome"],
            "correct": result["correct"],
            "grade_details": result.get("grade_details"),
        },
    }
    return {**body, "closure_sha256": sha256_digest(body)}


def write_recovery_closure(
    repo: Path,
    *,
    output: Path | None = None,
    primary_root: Path | None = None,
    replacement_root: Path | None = None,
) -> dict[str, Any]:
    closure = build_recovery_closure(
        repo,
        primary_root=primary_root,
        replacement_root=replacement_root,
    )
    destination = output or (repo.resolve() / PRIMARY_RUN_ROOT / "recovery_closure.json")
    if not destination.is_absolute():
        destination = repo.resolve() / destination
    payload = canonical_json_bytes(closure)
    try:
        atomic_write_new(destination, payload)
    except FileExistsError:
        if destination.read_bytes() != payload:
            raise RuntimeError("recovery closure already exists with different evidence")
    return closure


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Close the bounded U8B Gate 2 one-row recovery locally"
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--primary-root", type=Path)
    parser.add_argument("--replacement-root", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    closure = write_recovery_closure(
        args.repo,
        output=args.output,
        primary_root=args.primary_root,
        replacement_root=args.replacement_root,
    )
    print(canonical_json_bytes(closure).decode("utf-8"))
    return 0


__all__ = [
    "PRIMARY_RUN_ROOT",
    "RECOVERY_CANDIDATE_ID",
    "RECOVERY_MAXIMUM_DEBIT_USD",
    "RECOVERY_MODEL",
    "RECOVERY_POSITION",
    "RECOVERY_ROUTE",
    "REPLACEMENT_RUN_ROOT",
    "build_recovery_closure",
    "recovery_replacement_protocol",
    "validate_recovery_source",
    "write_recovery_closure",
]


if __name__ == "__main__":
    raise SystemExit(main())
