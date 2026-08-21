from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from lab.eval_v2.exposure_ledger import (
    audit_exposure_cohort,
    claim_exposure_candidate,
    create_exposure_genesis,
    load_exposure_ledger,
    reconcile_exposure_claims,
    register_exposure_genesis,
    registered_exposure_families,
)

ROOT = Path(__file__).resolve().parents[2]
LEDGER_V1 = ROOT / "lab/eval_v2/fixtures/u8b_pairwise_exposure_ledger_v1.json"
LEDGER_V2 = ROOT / "lab/eval_v2/fixtures/u8b_pairwise_exposure_ledger_v2.json"


def _reference(path: Path, *, root: Path = ROOT) -> dict[str, str]:
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "family_id": "u8b-pairwise-unused-heldout-v1",
        "cohort_policy": "disjoint",
    }


def _copy_ledger_chain(tmp_path: Path) -> Path:
    for ledger_path in (LEDGER_V1, LEDGER_V2):
        destination = tmp_path / ledger_path.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ledger_path, destination)
    for ledger_path in (LEDGER_V1, LEDGER_V2):
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
        for entry in payload["entries"]:
            for artifact in (entry["spec_snapshot"], entry["result"]):
                source = ROOT / artifact["path"]
                destination = tmp_path / artifact["path"]
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
    return tmp_path / LEDGER_V2.relative_to(ROOT)


def _write_open_family(
    tmp_path: Path,
    candidate_ids: tuple[str, ...] = ("candidate-a",),
    *,
    family_id: str = "open-family",
    run_name: str = "open-family",
) -> tuple[dict[str, str], dict[str, str]]:
    def ids_digest(values: tuple[str, ...]) -> str:
        return hashlib.sha256("".join(f"{value}\n" for value in values).encode()).hexdigest()

    run_root = f"lab/eval_v2/runs/{run_name}"
    spec_path = tmp_path / run_root / "spec.snapshot.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(
        json.dumps(
            {
                "run_root": run_root,
                "samples": [{"candidate_id": candidate_id} for candidate_id in candidate_ids],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    spec_reference = {
        "path": spec_path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
    }
    ledger_path = tmp_path / f"lab/eval_v2/fixtures/{family_id}-ledger-v1.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps(
            {
                "schema_version": "heldout-exposure-ledger/v1",
                "family_id": family_id,
                "status": "open",
                "exposure_boundary": "runtime_run_invoked",
                "digest_encoding": "utf8_candidate_id_newline_in_order",
                "predecessor": None,
                "candidate_universe_ids": list(candidate_ids),
                "candidate_universe_sha256": ids_digest(candidate_ids),
                "entries": [],
                "cumulative_exposed_candidate_ids": [],
                "cumulative_exposed_candidate_ids_sha256": ids_digest(()),
                "remaining_candidate_ids": list(candidate_ids),
                "remaining_candidate_ids_sha256": ids_digest(candidate_ids),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    reference = {
        "path": ledger_path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
        "family_id": family_id,
        "cohort_policy": "exact_remaining",
    }
    spec_path.write_text(
        json.dumps(
            {
                "schema_version": "successor-runtime-spike/v2",
                "status": "preregistered",
                "run_root": run_root,
                "samples": [{"candidate_id": candidate_id} for candidate_id in candidate_ids],
                "decision_rule": {"mode": "heldout_plumbing_contract_v1"},
                "exposure_ledger": reference,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    spec_reference["sha256"] = hashlib.sha256(spec_path.read_bytes()).hexdigest()
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry = (
        json.loads(registry_path.read_text(encoding="utf-8"))
        if registry_path.exists()
        else {"schema_version": "heldout-exposure-heads/v1", "families": {}}
    )
    registry["families"][family_id] = {
        "path": reference["path"],
        "sha256": reference["sha256"],
        "claim_head": None,
    }
    registry_path.write_text(
        json.dumps(registry, indent=2) + "\n",
        encoding="utf-8",
    )
    return reference, spec_reference


def _write_case_brief_family(
    tmp_path: Path,
    candidate_ids: tuple[str, ...] = ("case-a", "case-b"),
) -> tuple[dict[str, str], dict[str, str]]:
    output = tmp_path / "lab/eval_v2/fixtures/case-brief-test-exposure-ledger-v1.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    reference = create_exposure_genesis(
        family_id="case-brief-test-family",
        candidate_ids=candidate_ids,
        scientific_manifest_sha256="a" * 64,
        output_path=output,
        repo_root=tmp_path,
    )
    register_exposure_genesis(reference, repo_root=tmp_path)
    spec_path = tmp_path / "lab/eval_v2/runs/case-brief-test/spec.snapshot.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec = {
        "schema_version": "bill-case-brief-run-spec/v1",
        "claim_adapter": "bill-case-brief/v1",
        "run_id": "case-brief-test",
        "scientific_manifest_sha256": "a" * 64,
        "exposure_ledger": reference,
        "cases": [{"case_id": candidate_id} for candidate_id in candidate_ids],
    }
    spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    spec_reference = {
        "path": spec_path.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
    }
    return reference, spec_reference


def test_identical_exposure_genesis_publication_is_idempotent(tmp_path: Path) -> None:
    output = tmp_path / "lab/eval_v2/fixtures/idempotent-exposure.json"
    output.parent.mkdir(parents=True)
    kwargs = {
        "family_id": "idempotent-family",
        "candidate_ids": ("case-a",),
        "scientific_manifest_sha256": "a" * 64,
        "output_path": output,
        "repo_root": tmp_path,
    }

    first = create_exposure_genesis(**kwargs)
    second = create_exposure_genesis(**kwargs)

    assert second == first


def test_real_exposure_chain_is_digest_pinned_and_exhausts_the_cohort() -> None:
    ledger = load_exposure_ledger(_reference(LEDGER_V2), repo_root=ROOT)

    assert ledger.family_id == "u8b-pairwise-unused-heldout-v1"
    assert len(ledger.chain) == 2
    assert len(ledger.entries) == 3
    assert len(ledger.candidate_universe_ids) == 35
    assert len(ledger.exposed_candidate_ids) == 35
    assert ledger.remaining_candidate_ids == ()
    assert ledger.entries[1].previously_exposed_candidate_ids == (
        "1743b3c5a6eb3ad45d370d67985fba835051e0c501ac03b1185acdc4d60f879f",
    )


def test_ledger_rejects_predecessor_or_run_artifact_tampering(tmp_path: Path) -> None:
    head = _copy_ledger_chain(tmp_path)
    head_payload = json.loads(head.read_text(encoding="utf-8"))
    predecessor = tmp_path / head_payload["predecessor"]["path"]
    predecessor.write_text(predecessor.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="predecessor ledger digest"):
        load_exposure_ledger(_reference(head, root=tmp_path), repo_root=tmp_path)

    head = _copy_ledger_chain(tmp_path / "artifact")
    head_payload = json.loads(head.read_text(encoding="utf-8"))
    result = tmp_path / "artifact" / head_payload["entries"][0]["result"]["path"]
    result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="result artifact digest"):
        load_exposure_ledger(
            _reference(head, root=tmp_path / "artifact"),
            repo_root=tmp_path / "artifact",
        )


def test_appended_ledger_cannot_resubmit_an_exposed_candidate(tmp_path: Path) -> None:
    head = _copy_ledger_chain(tmp_path)
    head_payload = json.loads(head.read_text(encoding="utf-8"))
    predecessor_payload = json.loads(
        (tmp_path / head_payload["predecessor"]["path"]).read_text(encoding="utf-8")
    )
    prior_recovery = predecessor_payload["entries"][1]
    head_payload["entries"] = [
        {
            "sequence": 3,
            "run_id": "illegal-repeat",
            "spec_snapshot": prior_recovery["spec_snapshot"],
            "result": prior_recovery["result"],
            "historical_overlap_reason": "not permitted outside the root historical import",
        }
    ]
    head.write_text(json.dumps(head_payload, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="resubmits an exposed candidate"):
        load_exposure_ledger(_reference(head, root=tmp_path), repo_root=tmp_path)


def test_exposure_audit_rejects_overlap_and_out_of_family_candidates() -> None:
    reference = _reference(LEDGER_V2)
    exposed = json.loads(
        (
            ROOT / "lab/eval_v2/runs/successor_local_qwen35_heldout_plumbing_v3/result.json"
        ).read_text(encoding="utf-8")
    )["candidate_ledger"]["submitted"][0]

    overlap = audit_exposure_cohort(reference, (exposed,), repo_root=ROOT)
    outside = audit_exposure_cohort(reference, ("not-in-this-family",), repo_root=ROOT)

    assert overlap["valid"] is False
    assert overlap["overlapping_candidate_ids"] == [exposed]
    assert "candidate_already_exposed" in overlap["reasons"]
    assert outside["valid"] is False
    assert outside["outside_candidate_ids"] == ["not-in-this-family"]
    assert "candidate_outside_ledger_universe" in outside["reasons"]


def test_exact_remaining_policy_accepts_the_pre_v3_recovery_cohort() -> None:
    reference = {
        **_reference(LEDGER_V1),
        "cohort_policy": "exact_remaining",
    }
    v3_spec = json.loads(
        (ROOT / "lab/eval_v2/specs/successor_local_qwen35_heldout_plumbing_v3.json").read_text(
            encoding="utf-8"
        )
    )
    proposed = tuple(sample["candidate_id"] for sample in v3_spec["samples"])

    audit = audit_exposure_cohort(reference, proposed, repo_root=ROOT)

    assert audit["valid"] is True
    assert audit["prior_exposed_count"] == 1
    assert audit["remaining_count"] == 34
    assert audit["reasons"] == []


def test_live_audit_rejects_a_valid_but_stale_family_head() -> None:
    reference = {
        **_reference(LEDGER_V1),
        "cohort_policy": "exact_remaining",
    }
    v3_spec = json.loads(
        (ROOT / "lab/eval_v2/specs/successor_local_qwen35_heldout_plumbing_v3.json").read_text(
            encoding="utf-8"
        )
    )

    audit = audit_exposure_cohort(
        reference,
        tuple(sample["candidate_id"] for sample in v3_spec["samples"]),
        repo_root=ROOT,
        require_current_head=True,
    )

    assert audit["valid"] is False
    assert audit["reasons"] == ["ledger_not_current_head"]


def test_registry_rollback_cannot_make_an_ancestor_canonical(tmp_path: Path) -> None:
    _copy_ledger_chain(tmp_path)
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry_path.write_text(
        json.dumps(
            {
                "schema_version": "heldout-exposure-heads/v1",
                "families": {
                    "u8b-pairwise-unused-heldout-v1": {
                        "path": LEDGER_V1.relative_to(ROOT).as_posix(),
                        "sha256": hashlib.sha256(LEDGER_V1.read_bytes()).hexdigest(),
                        "claim_head": None,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    reference = _reference(tmp_path / LEDGER_V1.relative_to(ROOT), root=tmp_path)

    audit = audit_exposure_cohort(
        reference,
        ("ac9a5da2be27e12518375b26e9ebf7a29367fe6f5eb5bdc40932e5d05f264ae1",),
        repo_root=tmp_path,
        require_current_head=True,
    )

    assert audit["valid"] is False
    assert audit["reasons"] == ["ledger_invalid"]
    assert "unique maximal family snapshot" in audit["error"]


def test_write_ahead_claim_survives_without_a_result_and_blocks_reuse(tmp_path: Path) -> None:
    reference, spec_reference = _write_open_family(tmp_path)

    artifact = claim_exposure_candidate(
        reference,
        "candidate-a",
        spec_snapshot=spec_reference,
        run_id="lab/eval_v2/runs/open-family",
        repo_root=tmp_path,
    )

    assert (
        hashlib.sha256((tmp_path / artifact["path"]).read_bytes()).hexdigest() == artifact["sha256"]
    )
    audit = audit_exposure_cohort(
        reference,
        ("candidate-a",),
        repo_root=tmp_path,
        require_current_head=True,
    )
    assert audit["valid"] is False
    assert audit["write_ahead_claim_count"] == 1
    assert audit["reasons"] == [
        "candidate_already_exposed",
        "cohort_differs_from_exact_remaining_set",
    ]
    with pytest.raises(ValueError, match="already exposed"):
        claim_exposure_candidate(
            reference,
            "candidate-a",
            spec_snapshot=spec_reference,
            run_id="lab/eval_v2/runs/open-family",
            repo_root=tmp_path,
        )


def test_missing_journaled_claim_fails_closed(tmp_path: Path) -> None:
    reference, spec_reference = _write_open_family(tmp_path)
    artifact = claim_exposure_candidate(
        reference,
        "candidate-a",
        spec_snapshot=spec_reference,
        run_id="lab/eval_v2/runs/open-family",
        repo_root=tmp_path,
    )
    (tmp_path / artifact["path"]).unlink()

    audit = audit_exposure_cohort(
        reference,
        ("candidate-a",),
        repo_root=tmp_path,
        require_current_head=True,
    )

    assert audit["valid"] is False
    assert audit["reasons"] == ["ledger_invalid"]
    assert "claim artifact is unavailable" in audit["error"]


def test_rolled_back_claim_tip_with_orphan_journal_fails_closed(tmp_path: Path) -> None:
    reference, spec_reference = _write_open_family(
        tmp_path,
        ("candidate-a", "candidate-b"),
    )
    first = claim_exposure_candidate(
        reference,
        "candidate-a",
        spec_snapshot=spec_reference,
        run_id="lab/eval_v2/runs/open-family",
        repo_root=tmp_path,
    )
    second = claim_exposure_candidate(
        reference,
        "candidate-b",
        spec_snapshot=spec_reference,
        run_id="lab/eval_v2/runs/open-family",
        repo_root=tmp_path,
    )
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry["families"]["open-family"]["claim_head"] = {
        "path": first["journal_path"],
        "sha256": first["journal_sha256"],
    }
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    (tmp_path / second["path"]).unlink()

    audit = audit_exposure_cohort(
        reference,
        ("candidate-b",),
        repo_root=tmp_path,
        require_current_head=True,
    )

    assert audit["valid"] is False
    assert audit["reasons"] == ["ledger_invalid"]
    assert "journal differs from its canonical head" in audit["error"]


def test_registry_must_catalog_every_discovered_family(tmp_path: Path) -> None:
    _write_open_family(tmp_path)
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry["families"].clear()
    registry_path.write_text(json.dumps(registry), encoding="utf-8")

    with pytest.raises(ValueError, match="complete family catalog"):
        registered_exposure_families(("candidate-a",), repo_root=tmp_path)

    registry_path.unlink()
    with pytest.raises(ValueError, match="registry is unavailable"):
        registered_exposure_families(("candidate-a",), repo_root=tmp_path)


def test_existing_unlocked_registry_lock_file_is_recoverable(tmp_path: Path) -> None:
    reference, spec_reference = _write_open_family(tmp_path)
    lock_path = tmp_path / "lab/eval_v2/fixtures/.heldout-exposure-heads.lock"
    lock_path.write_bytes(b"\0")

    artifact = claim_exposure_candidate(
        reference,
        "candidate-a",
        spec_snapshot=spec_reference,
        run_id="lab/eval_v2/runs/open-family",
        repo_root=tmp_path,
    )

    assert (tmp_path / artifact["journal_path"]).is_file()


def test_two_family_claims_preserve_both_registry_heads(tmp_path: Path) -> None:
    first_reference, first_spec = _write_open_family(tmp_path)
    second_reference, second_spec = _write_open_family(
        tmp_path,
        ("candidate-b",),
        family_id="second-family",
        run_name="second-family",
    )

    first = claim_exposure_candidate(
        first_reference,
        "candidate-a",
        spec_snapshot=first_spec,
        run_id="lab/eval_v2/runs/open-family",
        repo_root=tmp_path,
    )
    second = claim_exposure_candidate(
        second_reference,
        "candidate-b",
        spec_snapshot=second_spec,
        run_id="lab/eval_v2/runs/second-family",
        repo_root=tmp_path,
    )

    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    families = json.loads(registry_path.read_text(encoding="utf-8"))["families"]
    assert families["open-family"]["claim_head"] == {
        "path": first["journal_path"],
        "sha256": first["journal_sha256"],
    }
    assert families["second-family"]["claim_head"] == {
        "path": second["journal_path"],
        "sha256": second["journal_sha256"],
    }


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        ("schema", "successor-runtime-spike/v2"),
        ("decision", "heldout plumbing contract"),
        ("family", "not bound to its ledger head"),
        ("run_root", "run_id differs"),
    ],
)
def test_claim_rejects_unbound_specs(tmp_path: Path, mutation: str, match: str) -> None:
    reference, spec_reference = _write_open_family(tmp_path)
    spec_path = tmp_path / spec_reference["path"]
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if mutation == "schema":
        spec["schema_version"] = "successor-runtime-spike/v1"
    elif mutation == "decision":
        spec["decision_rule"]["mode"] = "absolute_contract"
    elif mutation == "family":
        spec["exposure_ledger"]["family_id"] = "another-family"
    else:
        spec["run_root"] = "lab/eval_v2/runs/another-run"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    spec_reference["sha256"] = hashlib.sha256(spec_path.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match=match):
        claim_exposure_candidate(
            reference,
            "candidate-a",
            spec_snapshot=spec_reference,
            run_id="lab/eval_v2/runs/open-family",
            repo_root=tmp_path,
        )


def test_malformed_pinned_shape_returns_a_structured_invalid_audit(tmp_path: Path) -> None:
    reference, _ = _write_open_family(tmp_path)
    ledger_path = tmp_path / reference["path"]
    payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    payload["status"] = []
    ledger_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    reference["sha256"] = hashlib.sha256(ledger_path.read_bytes()).hexdigest()
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry["families"]["open-family"]["sha256"] = reference["sha256"]
    registry_path.write_text(json.dumps(registry), encoding="utf-8")

    audit = audit_exposure_cohort(reference, ("candidate-a",), repo_root=tmp_path)

    assert audit["valid"] is False
    assert audit["reasons"] == ["ledger_invalid"]
    assert "status is invalid" in audit["error"]


def test_ledger_rejects_contradictory_completion_state(tmp_path: Path) -> None:
    head = _copy_ledger_chain(tmp_path)
    head_payload = json.loads(head.read_text(encoding="utf-8"))
    result_path = tmp_path / head_payload["entries"][0]["result"]["path"]
    result = json.loads(result_path.read_text(encoding="utf-8"))
    result["candidate_ledger"]["completed"] = list(
        reversed(result["candidate_ledger"]["completed"])
    )
    result_path.write_text(json.dumps(result) + "\n", encoding="utf-8")
    head_payload["entries"][0]["result"]["sha256"] = hashlib.sha256(
        result_path.read_bytes()
    ).hexdigest()
    head.write_text(json.dumps(head_payload) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="completion ledgers"):
        load_exposure_ledger(_reference(head, root=tmp_path), repo_root=tmp_path)


def test_v2_result_requires_explicit_reconciled_trajectory_counts(tmp_path: Path) -> None:
    reference, spec_reference = _write_open_family(tmp_path)
    result_path = tmp_path / "lab/eval_v2/runs/open-family/result.json"
    result = {
        "spec_snapshot": spec_reference,
        "candidate_ledger": {
            "selected": ["candidate-a"],
            "submitted": ["candidate-a"],
            "completed": ["candidate-a"],
            "scored": ["candidate-a"],
            "still_sealed": [],
        },
        "captured_trajectory_count": 1,
        "trajectory_count": 1,
        "cells": [
            {
                "samples": [
                    {
                        "candidate_id": "candidate-a",
                        "operational_status": "MODEL_OUTCOME",
                        "scores": {},
                    }
                ]
            }
        ],
    }
    result_path.write_text(json.dumps(result), encoding="utf-8")
    ledger_path = tmp_path / reference["path"]
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"] = [
        {
            "sequence": 1,
            "run_id": "lab/eval_v2/runs/open-family",
            "spec_snapshot": spec_reference,
            "result": {
                "path": result_path.relative_to(tmp_path).as_posix(),
                "sha256": hashlib.sha256(result_path.read_bytes()).hexdigest(),
            },
        }
    ]
    ledger["cumulative_exposed_candidate_ids"] = ["candidate-a"]
    ledger["cumulative_exposed_candidate_ids_sha256"] = hashlib.sha256(b"candidate-a\n").hexdigest()
    ledger["remaining_candidate_ids"] = []
    ledger["remaining_candidate_ids_sha256"] = hashlib.sha256(b"").hexdigest()
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    reference["sha256"] = hashlib.sha256(ledger_path.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="submitted trajectory count must be an integer"):
        load_exposure_ledger(reference, repo_root=tmp_path)


def test_case_brief_genesis_registration_and_closed_claim_adapter(tmp_path: Path) -> None:
    reference, spec_reference = _write_case_brief_family(tmp_path)

    ledger = load_exposure_ledger(reference, repo_root=tmp_path)
    claim = claim_exposure_candidate(
        reference,
        "case-a",
        spec_snapshot=spec_reference,
        run_id="case-brief-test",
        repo_root=tmp_path,
    )
    audit = audit_exposure_cohort(reference, ("case-b",), repo_root=tmp_path)

    assert ledger.candidate_universe_ids == ("case-a", "case-b")
    assert claim["path"].endswith(".json")
    assert audit["valid"] is True
    assert audit["prior_exposed_count"] == 1


def test_case_brief_genesis_registration_is_idempotent_but_not_retargetable(
    tmp_path: Path,
) -> None:
    reference, _ = _write_case_brief_family(tmp_path)

    first = register_exposure_genesis(reference, repo_root=tmp_path)
    second = register_exposure_genesis(reference, repo_root=tmp_path)

    assert first == second
    divergent = {**reference, "sha256": "b" * 64}
    with pytest.raises(ValueError, match="digest mismatch"):
        register_exposure_genesis(divergent, repo_root=tmp_path)


def test_reconciliation_adopts_a_valid_orphan_journal_without_reinvocation(
    tmp_path: Path,
) -> None:
    reference, spec_reference = _write_case_brief_family(tmp_path)
    registry_path = tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json"
    before_claim = registry_path.read_bytes()
    claim_exposure_candidate(
        reference,
        "case-a",
        spec_snapshot=spec_reference,
        run_id="case-brief-test",
        repo_root=tmp_path,
    )
    registry_path.write_bytes(before_claim)

    recovered = reconcile_exposure_claims(reference, repo_root=tmp_path)
    audit = audit_exposure_cohort(reference, ("case-b",), repo_root=tmp_path)

    assert recovered["adopted"] is True
    assert audit["valid"] is True
    assert audit["prior_exposed_count"] == 1
