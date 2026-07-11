"""Fail-closed train/eval structural-overlap audit for Round 6 launch gates.

The old split audit correctly separated answerable real-member instances, but refusal twins
were split-exempt and could reuse model-visible event/name constructions under a new seed.
This module compares the frozen corpus universe with a candidate gate at several independent
levels. It is intentionally stricter than instance-id inequality.

Example (the known-contaminated r5gate0 diagnostic):

    python -m lab.experiments.structural_overlap_audit \
        --candidate-manifest lab/runs/manifest_r5gate0.json --report out.json

Add ``--strict`` for a launch gate: any overlap exits nonzero.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

RUNS = Path("lab/runs")
REFERENCE_CORPUS_MANIFESTS = (
    "corpus_manifest_r4teach0.json",
    "corpus_manifest_r4teach1.json",
    "corpus_manifest_r5dist0.json",
    "corpus_manifest_r5teach0.json",
    "corpus_manifest_r5teach2.json",
    "corpus_manifest_r5teach3.json",
)
_BIOGUIDE_RE = re.compile(r"\b[A-Z]\d{6}\b")
_EVENT_RE = re.compile(r"\bus-(?:house|senate)-[a-z0-9-]+\b", re.IGNORECASE)
_NX_RE = re.compile(r"\bNX-[A-Za-z0-9-]+\b", re.IGNORECASE)
_MEMBER_LABEL_RE = re.compile(r"rep\.\s+.*?\[[DRIL]-[A-Z]{2}-\d+\]", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")

_AXES = (
    "normalized_prompt",
    "real_member_id",
    "real_member_tuple",
    "vote_event_id",
    "entity_tuple",
    "fictional_component",
    "construction_pattern",
)


@dataclass(frozen=True)
class Item:
    source: str
    instance_id: str
    template_id: str
    prompt: str
    is_refusal: bool


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_prompt(prompt: str) -> str:
    return _SPACE_RE.sub(" ", unicodedata.normalize("NFKC", prompt).strip()).casefold()


def _fictional_names(item: Item) -> tuple[str, ...]:
    """Extract model-visible fictional names independently of the generator's name pools."""
    if not item.is_refusal:
        return ()
    if ":refusal:ambiguous:" in item.instance_id.casefold():
        return ()  # real-name ambiguity, not a renamed fictional entity
    prompt = _SPACE_RE.sub(" ", item.prompt.strip())
    patterns = {
        "lift.member_briefing5_118house": r"briefing for (.*?) covering",
        "lift.party_at_vote": r"party was (.*?) representing",
    }
    pattern = patterns.get(item.template_id)
    if pattern:
        match = re.search(pattern, prompt, re.IGNORECASE)
        if not match:
            return ()
        name = match.group(1)
        return () if _MEMBER_LABEL_RE.fullmatch(name) else (name,)
    if item.template_id == "lift.covoting_118house":
        match = re.search(r"did (.*?) and (.*?) cast opposing", prompt, re.IGNORECASE)
        if not match:
            return ()
        # The real member uses the public member label; the other segment is the fiction.
        return tuple(part for part in match.groups() if not _MEMBER_LABEL_RE.fullmatch(part))
    return ()


def _is_refusal(instance_id: str, row: dict) -> bool:
    return bool(row.get("is_refusal")) or ":refusal:" in instance_id.casefold()


def _signature(item: Item) -> dict[str, set[str]]:
    text = f"{item.instance_id} {item.prompt}"
    members = tuple(sorted(set(_BIOGUIDE_RE.findall(text))))
    events = tuple(sorted({x.casefold() for x in _EVENT_RE.findall(text)}))
    names = _fictional_names(item)
    fictional = {x.casefold() for x in _NX_RE.findall(text)}
    for name in names:
        fictional.add(normalize_prompt(name))
        fictional.update(word.casefold() for word in _WORD_RE.findall(name))

    entity_tuple = json.dumps(
        [item.template_id, list(members), list(events)], separators=(",", ":")
    )
    out = {
        "normalized_prompt": {normalize_prompt(item.prompt)},
        "real_member_id": set(members),
        "real_member_tuple": {json.dumps(members)} if members else set(),
        # A bare event id is leakage-relevant for a refusal twin because the fictional entity
        # is deliberately absent; for answerable rows, many held-out members legitimately vote
        # on the same roll call, so the full template/member/event tuple is the correct unit.
        "vote_event_id": set(events) if item.is_refusal else set(),
        "entity_tuple": {entity_tuple} if members or events else set(),
        "fictional_component": fictional,
        "construction_pattern": set(),
    }
    if item.is_refusal:
        pattern = normalize_prompt(item.prompt)
        pattern = _EVENT_RE.sub("<vote-event>", pattern)
        pattern = _NX_RE.sub("<fictional-id>", pattern)
        pattern = _MEMBER_LABEL_RE.sub("<real-member>", pattern)
        for name in sorted(names, key=len, reverse=True):
            pattern = pattern.replace(normalize_prompt(name), "<fictional-person>")
        out["construction_pattern"] = {f"{item.template_id}|{pattern}"}
    return out


def _index(items: list[Item]) -> dict[str, dict[str, list[Item]]]:
    out = {axis: defaultdict(list) for axis in _AXES}
    for item in items:
        for axis, values in _signature(item).items():
            for value in values:
                out[axis][value].append(item)
    return out


def _corpus_manifests(runs: Path = RUNS) -> list[Path]:
    """The frozen pre-Round-6 reference universe; never an auto-growing glob."""
    manifests = [runs / name for name in REFERENCE_CORPUS_MANIFESTS]
    missing = [str(path) for path in manifests if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"missing frozen corpus manifests: {missing}")
    return manifests


def load_corpus_items(manifests: list[Path] | None = None) -> tuple[list[Item], dict[str, str]]:
    manifests = manifests or _corpus_manifests()
    items: list[Item] = []
    hashes: dict[str, str] = {}
    for manifest_path in manifests:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        corpus_path = manifest_path.parent / manifest["corpus_path"]
        if not corpus_path.is_file():
            raise FileNotFoundError(corpus_path)
        hashes[manifest_path.as_posix()] = _sha256(manifest_path)
        hashes[corpus_path.as_posix()] = _sha256(corpus_path)
        for line in corpus_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            key = row.get("key")
            if not isinstance(key, list) or not key:
                raise ValueError(f"malformed corpus key in {corpus_path}")
            instance_id = str(key[0])
            items.append(
                Item(
                    source=corpus_path.name,
                    instance_id=instance_id,
                    template_id=row["template_id"],
                    prompt=row["prompt"],
                    is_refusal=_is_refusal(instance_id, row),
                )
            )
    return items, dict(sorted(hashes.items()))


def load_candidate_items(manifest_path: Path) -> tuple[list[Item], dict[str, str]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    names = manifest.get("cell_files") or []
    if not names or len(names) != len(set(names)):
        raise ValueError("candidate manifest cell_files must be non-empty and unique")
    hashes = {manifest_path.as_posix(): _sha256(manifest_path)}
    by_key: dict[tuple[str, str], Item] = {}
    for name in names:
        path = manifest_path.parent / name
        if not path.is_file():
            raise FileNotFoundError(path)
        hashes[path.as_posix()] = _sha256(path)
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            item = Item(
                source=path.name,
                instance_id=row["instance_id"],
                template_id=row["template_id"],
                prompt=row["prompt"],
                is_refusal=_is_refusal(row["instance_id"], row),
            )
            key = (item.template_id, item.instance_id)
            prior = by_key.get(key)
            if prior is not None and (prior.prompt, prior.is_refusal) != (
                item.prompt,
                item.is_refusal,
            ):
                raise ValueError(f"inconsistent duplicate candidate instance: {key}")
            by_key[key] = item
    return list(by_key.values()), dict(sorted(hashes.items()))


def audit(reference: list[Item], candidate: list[Item], *, examples: int = 10) -> dict:
    ref_index, cand_index = _index(reference), _index(candidate)
    axes = {}
    for axis in _AXES:
        shared = sorted(set(ref_index[axis]) & set(cand_index[axis]))
        detail = []
        for value in shared[:examples]:
            detail.append(
                {
                    "value": value,
                    "reference_instances": sorted({x.instance_id for x in ref_index[axis][value]})[
                        :examples
                    ],
                    "candidate_instances": sorted({x.instance_id for x in cand_index[axis][value]})[
                        :examples
                    ],
                }
            )
        axes[axis] = {"overlap_count": len(shared), "examples": detail}
    return {
        "reference_instances": len(reference),
        "candidate_instances": len(candidate),
        "pass": all(axes[axis]["overlap_count"] == 0 for axis in _AXES),
        "axes": axes,
    }


def items_from_instances(instances: list, *, source: str) -> list[Item]:
    """Project generated Instance objects before sampling; fail on inconsistent duplicates."""
    by_key: dict[tuple[str, str], Item] = {}
    for instance in instances:
        item = Item(
            source=source,
            instance_id=instance.instance_id,
            template_id=instance.template_id,
            prompt=instance.prompt,
            is_refusal=bool(instance.is_refusal),
        )
        key = (item.template_id, item.instance_id)
        prior = by_key.get(key)
        if prior is not None and prior != item:
            raise ValueError(f"inconsistent duplicate generated instance: {key}")
        by_key[key] = item
    return list(by_key.values())


def build_instance_report(instances: list, *, source: str) -> dict:
    reference, reference_hashes = load_corpus_items()
    candidate = items_from_instances(instances, source=source)
    canonical = [
        {
            "instance_id": item.instance_id,
            "is_refusal": item.is_refusal,
            "prompt": item.prompt,
            "template_id": item.template_id,
        }
        for item in sorted(candidate, key=lambda x: (x.template_id, x.instance_id))
    ]
    candidate_hash = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    report = audit(reference, candidate)
    report.update(
        {
            "protocol": "REV 6.0 structural overlap pre-sampling launch gate",
            "candidate_source": source,
            "candidate_signature_sha256": candidate_hash,
            "reference_manifest_count": len(_corpus_manifests()),
            "input_sha256": reference_hashes,
        }
    )
    return report


def enforce_instance_overlap_gate(
    instances: list,
    *,
    source: str,
    report_path: Path,
    admission_controller=None,
    admission_decision=None,
    admission_purpose=None,
) -> dict:
    """Write evidence on both outcomes and stop before sampling if any channel overlaps."""
    from lab.qualification.admission import (
        AdmissionDeniedError,
        AdmissionPurpose,
        admitted_output_dir,
        enforce_admission,
    )

    purpose = admission_purpose or AdmissionPurpose.QUALIFICATION_EVIDENCE
    admission_decision = enforce_admission(
        admission_controller,
        admission_decision,
        purpose=purpose,
    )
    output_dir = admitted_output_dir(
        admission_controller,
        admission_decision,
        purpose=purpose,
    )
    report_path = Path(report_path).resolve()
    if report_path.parent != output_dir.resolve():
        raise AdmissionDeniedError("overlap report escaped its admitted output namespace")
    report = build_instance_report(instances, source=source)
    if purpose == AdmissionPurpose.QUALIFICATION_EVIDENCE:
        from lab.qualification.diagnostic_reporting import labeled

        report = labeled(report)
    payload = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")
    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=purpose,
    )
    from lab.qualification.store import atomic_write

    atomic_write(report_path, payload)
    if not report["pass"]:
        counts = {
            axis: result["overlap_count"]
            for axis, result in report["axes"].items()
            if result["overlap_count"]
        }
        raise RuntimeError(
            f"STRUCTURAL OVERLAP STOP for {source}: {counts}; evidence={report_path}"
        )
    return report


def build_report(candidate_manifest: Path) -> dict:
    reference, reference_hashes = load_corpus_items()
    candidate, candidate_hashes = load_candidate_items(candidate_manifest)
    report = audit(reference, candidate)
    report.update(
        {
            "protocol": "REV 6.0 structural overlap launch gate",
            "candidate_manifest": candidate_manifest.as_posix(),
            "reference_manifest_count": len(_corpus_manifests()),
            "input_sha256": {**reference_hashes, **candidate_hashes},
        }
    )
    return report


def main(*, admission_controller=None, admission_decision=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-manifest", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    from lab.qualification.diagnostic_reporting import (
        labeled,
        publish_json,
        require_diagnostic_publication,
    )

    report = build_report(args.candidate_manifest)
    if args.report:
        admission_decision, output_dir = require_diagnostic_publication(
            admission_controller, admission_decision, run_id="structural-overlap-audit"
        )
        report = labeled(report)
        publish_json(
            output_dir / args.report.name,
            report,
            controller=admission_controller,
            decision=admission_decision,
        )
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    print(rendered, end="")
    return 1 if args.strict and not report["pass"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
