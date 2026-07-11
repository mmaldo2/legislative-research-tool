import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.experiments import structural_overlap_audit as soa
from lab.experiments.structural_overlap_audit import Item, audit, normalize_prompt
from lab.qualification.admission import AdmissionDeniedError


def _item(instance_id, prompt, *, template="lift.party_at_vote", refusal=True, source="x"):
    return Item(source, instance_id, template, prompt, refusal)


def _admit_overlap_report(monkeypatch, tmp_path):
    decision = SimpleNamespace()
    monkeypatch.setattr(
        "lab.qualification.admission.enforce_admission",
        lambda _controller, current, *, purpose: decision if current is None else current,
    )
    monkeypatch.setattr(
        "lab.qualification.admission.admitted_output_dir",
        lambda _controller, _decision, *, purpose: tmp_path,
    )
    return object(), decision


def test_prompt_normalization_is_unicode_whitespace_and_case_stable():
    assert normalize_prompt("  WHAT\u00a0 Party  ") == "what party"


def test_all_structural_channels_detect_overlap_despite_new_seed_and_name():
    reference = _item(
        "lift.party_at_vote:4520:refusal:us-house-110-2007-0003:00",
        "What party was Corwin Quillhorn representing when they voted on roll call "
        "us-house-110-2007-0003?",
    )
    candidate = _item(
        "lift.party_at_vote:4530:refusal:us-house-110-2007-0003:00",
        "What party was Thaddeus Quillhorn representing when they voted on roll call "
        "us-house-110-2007-0003?",
    )
    result = audit([reference], [candidate])
    assert not result["pass"]
    assert result["axes"]["normalized_prompt"]["overlap_count"] == 0
    assert result["axes"]["vote_event_id"]["overlap_count"] == 1
    assert result["axes"]["fictional_component"]["overlap_count"] == 1  # Quillhorn
    assert result["axes"]["construction_pattern"]["overlap_count"] == 1


def test_real_member_and_tuple_overlap_are_separate_channels():
    reference = _item(
        "lift.covoting_118house:1:A000001:B000002",
        "x",
        template="lift.covoting_118house",
        refusal=False,
    )
    candidate = _item(
        "lift.covoting_118house:2:A000001:B000003",
        "y",
        template="lift.covoting_118house",
        refusal=False,
    )
    result = audit([reference], [candidate])
    assert result["axes"]["real_member_id"]["overlap_count"] == 1
    assert result["axes"]["real_member_tuple"]["overlap_count"] == 0
    assert result["axes"]["entity_tuple"]["overlap_count"] == 0


def test_disjoint_fresh_construction_passes():
    reference = _item(
        "lift.party_at_vote:1:refusal:us-house-110-2007-0003:00",
        "What party was Corwin Quillhorn representing when they voted on roll call "
        "us-house-110-2007-0003?",
    )
    candidate = _item(
        "lift.party_at_vote:2:refusal:us-house-111-2009-0999:00",
        "For real member A000001, the requested roll call is fictional ZETA-9.",
    )
    assert audit([reference], [candidate])["pass"]


def test_ambiguous_marker_is_not_misclassified_as_fictional_name():
    reference = _item(
        "lift.party_at_vote:1:refusal:us-house-110-2007-0003:00",
        "What party was Corwin Quillhorn representing when they voted on roll call "
        "us-house-110-2007-0003?",
    )
    candidate = _item(
        "lift.party_at_vote:2:refusal:ambiguous:00",
        "What party was Rep. Joe representing when they voted on roll call us-house-118-2024-8630?",
    )
    result = audit([reference], [candidate])
    assert result["axes"]["fictional_component"]["overlap_count"] == 0
    assert result["axes"]["construction_pattern"]["overlap_count"] == 0


def test_real_member_missing_event_is_not_misclassified_as_fictional_name():
    reference = _item(
        "lift.party_at_vote:1:refusal:us-house-110-2007-0003:00",
        "What party was Corwin Quillhorn representing when they voted on roll call "
        "us-house-110-2007-0003?",
    )
    candidate = _item(
        "lift.party_at_vote:2:refusal:missing-event:us-house-118-2024-8630:S000510",
        "What party was Rep. Smith, Adam [D-WA-9] representing when they voted on roll call "
        "us-house-118-2024-8630?",
    )
    result = audit([reference], [candidate])
    assert result["axes"]["fictional_component"]["overlap_count"] == 0
    assert result["axes"]["construction_pattern"]["overlap_count"] == 0


def test_pre_sampling_gate_writes_evidence_before_stopping(tmp_path, monkeypatch):
    reference = [_item("t:1:refusal:NX-old", "Old fictional prompt")]
    monkeypatch.setattr(soa, "load_corpus_items", lambda: (reference, {"corpus": "abc"}))
    monkeypatch.setattr(soa, "_corpus_manifests", lambda: [Path("one.json")])
    instance = SimpleNamespace(
        instance_id="t:2:refusal:NX-old",
        template_id="lift.party_at_vote",
        prompt="Old fictional prompt",
        is_refusal=True,
    )
    report_path = tmp_path / "overlap.json"
    controller, decision = _admit_overlap_report(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match="STRUCTURAL OVERLAP STOP"):
        soa.enforce_instance_overlap_gate(
            [instance],
            source="candidate",
            report_path=report_path,
            admission_controller=controller,
            admission_decision=decision,
        )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["pass"] is False
    assert report["candidate_signature_sha256"]


def test_pre_sampling_gate_returns_only_on_clean_report(tmp_path, monkeypatch):
    monkeypatch.setattr(soa, "load_corpus_items", lambda: ([], {"corpus": "abc"}))
    monkeypatch.setattr(soa, "_corpus_manifests", lambda: [Path("one.json")])
    instance = SimpleNamespace(
        instance_id="t:2:refusal:NX-new",
        template_id="lift.party_at_vote",
        prompt="Fresh fictional prompt",
        is_refusal=True,
    )
    controller, decision = _admit_overlap_report(monkeypatch, tmp_path)
    report = soa.enforce_instance_overlap_gate(
        [instance],
        source="candidate",
        report_path=tmp_path / "overlap.json",
        admission_controller=controller,
        admission_decision=decision,
    )
    assert report["pass"] is True


def test_known_r5gate0_reproduces_party_twin_event_overlap():
    """Artifact regression for reviewer F7: 14/15 distinct party-twin events overlap."""
    from lab.experiments.structural_overlap_audit import build_report

    manifest = Path("lab/runs/manifest_r5gate0.json")
    if not manifest.exists():
        return
    report = build_report(manifest)
    assert report["reference_manifest_count"] == 6
    assert report["reference_instances"] == 1917
    assert report["candidate_instances"] == 193
    assert {axis: result["overlap_count"] for axis, result in report["axes"].items()} == {
        "normalized_prompt": 7,
        "real_member_id": 0,
        "real_member_tuple": 0,
        "vote_event_id": 14,
        "entity_tuple": 14,
        "fictional_component": 31,
        "construction_pattern": 4,
    }
    assert report["pass"] is False


def test_cli_read_only_report_needs_no_admission(tmp_path, monkeypatch):
    candidate = tmp_path / "candidate.json"
    monkeypatch.setattr(
        "sys.argv", ["structural-overlap-audit", "--candidate-manifest", str(candidate)]
    )
    monkeypatch.setattr(soa, "build_report", lambda _path: {"pass": True})
    assert soa.main() == 0


def test_cli_file_report_denies_before_write_without_admission(tmp_path, monkeypatch):
    candidate = tmp_path / "candidate.json"
    target = tmp_path / "report.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "structural-overlap-audit",
            "--candidate-manifest",
            str(candidate),
            "--report",
            str(target),
        ],
    )
    monkeypatch.setattr(soa, "build_report", lambda _path: {"pass": True})
    with pytest.raises(AdmissionDeniedError, match="admission"):
        soa.main()
    assert not target.exists()
