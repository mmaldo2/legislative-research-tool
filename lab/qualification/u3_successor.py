"""Append-only U3 v2 authority, population, and substantive evidence.

The historical U3 schemas and verifier remain unchanged.  This module consumes their portable
source closure but never treats their retrospective population as successor authority.
"""

from __future__ import annotations

import itertools
import json
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import ArtifactRef, AuthorityModel, ExecutionMode
from .source_snapshot import (
    AuthoritativeSampleStratum,
    CandidateDisposition,
    CandidateEntry,
    CandidateRate,
    FrozenSourceSnapshot,
    NamedArtifactRef,
    Phase1EvidenceManifest,
    Phase1EvidenceRoot,
    SourceClosure,
    SourceSnapshotManifest,
    _hash_order,
    _member_determining_closure,
    _member_parent_split,
    _member_train_split,
    _pair_gold,
    _resolve,
    _semantic_resolve,
    _source_closure,
    canonical_document_bytes,
    load_source_snapshot,
    training_entity_census_from_payloads,
)

TASK_ID = "lift.pairwise2_118house"
SPEC_PATH = "lab/qualification/specs/phase1_pairwise2_v2.json"
PREDICATE_PATH = "docs/plans/2026-07-13-rev6.3-u3-successor-prereg.md"
OLD_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u3_draft.json"
OLD_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u3_draft.zip"
SUCCESSOR_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u3r1_draft.json"
SUCCESSOR_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip"
ANSWERABLE_CLASS = "answerable_pair"
AMBIGUITY_CLASS = "ambiguity_twin"
SUCCESSOR_CONSTRUCTION_CLASSES = frozenset((ANSWERABLE_CLASS, AMBIGUITY_CLASS))


class U3SuccessorError(ValueError):
    pass


def _full_sha(value: str, label: str) -> str:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


def _full_commit_sha(value: str, label: str) -> str:
    if len(value) != 40 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a full lowercase Git object SHA")
    return value


class ExposurePolicy(AuthorityModel):
    adapter_lineage_completeness: Literal["external-u8-u9-evidence-required"]
    construction_identity: Literal["unordered-person-pair-plus-task-congress-chamber-window/v2"]
    exact_pair_bound_gold_overlap: Literal["forbidden"]
    exact_prompt_overlap: Literal["forbidden"]
    exact_supervised_target_entity_overlap: Literal["forbidden"]
    individual_model_visible_evidence_entities: Literal["permitted-and-enumerated"]
    permitted_conclusion: Literal[
        "performance on new pair constructions over possibly model-visible individual entities"
    ]
    prohibited_conclusion: Literal[
        "generalization to wholly unseen legislators or an externally complete adapter lineage"
    ]


class SuccessorTaskContract(AuthorityModel):
    accepted_answer_shape: str
    answerability: str
    authoritative_interpretation: str
    authentic_workflow: str
    intended_construct: str
    legitimate_zero_shared_answer: dict[str, int]
    question_to_gold: str
    refusal_conditions: tuple[str, ...]
    zero_shared_policy: Literal["answer_zero"]

    @model_validator(mode="after")
    def _zero_is_answer(self):
        if self.legitimate_zero_shared_answer != {"agreements": 0, "shared_events": 0}:
            raise ValueError("zero-shared task authority must bind the exact 0/0 answer")
        if not self.refusal_conditions or any(
            "zero shared" in item.casefold() for item in self.refusal_conditions
        ):
            raise ValueError("zero shared events cannot remain a refusal condition")
        return self


class SuccessorPairwiseSpec(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-spec/v2"]
    task_id: Literal["lift.pairwise2_118house"]
    source_snapshot_sha256: str
    source_manifest_sha256: str
    training_input_sha256: dict[str, str]
    predicate_authority: Literal["docs/plans/2026-07-13-rev6.3-u3-successor-prereg.md"]
    selection_seed: int
    n_answerable: int = Field(ge=1)
    answerable_holdout_size: int = Field(ge=1)
    n_ambiguity_twins: int = Field(ge=1)
    ambiguity_universe_floor: int = Field(ge=1)
    ambiguity_query_min_matches: int = Field(ge=2)
    ambiguity_query_min_token_length: int = Field(ge=1)
    ambiguity_query_stop_words: tuple[str, ...]
    split: str
    train_split: str
    candidate_selection_procedure: Literal["eligible-universe-then-sha256-prefix/v2"]
    authoritative_sample_seed: int
    authoritative_sample_size: int = Field(ge=1)
    authoritative_sample_strata: tuple[AuthoritativeSampleStratum, ...]
    tolerated_source_error_rate: float = Field(gt=0.0, lt=1.0)
    authoritative_item_sample_size: int = Field(ge=1)
    authoritative_item_sampling: Literal["census-of-selected-answerable-population/v1"]
    boundary_classes: tuple[str, ...]
    minimum_boundary_evidence_per_class: Literal[1]
    shortcut_policies: tuple[str, ...]
    shortcut_max_exact_accuracy: float = Field(ge=0.0, lt=1.0)
    exposure_policy: ExposurePolicy
    task_contract: SuccessorTaskContract
    execution_mode: Literal["qualification_only"]
    analysis_only: Literal[True]
    claim_eligible: Literal[False]

    @field_validator("source_snapshot_sha256", "source_manifest_sha256")
    @classmethod
    def _sha(cls, value: str, info):
        return _full_sha(value, info.field_name)

    @model_validator(mode="after")
    def _frozen_contract(self):
        if tuple(sorted(set(self.ambiguity_query_stop_words))) != self.ambiguity_query_stop_words:
            raise ValueError("ambiguity stop words must be sorted and unique")
        if tuple(sorted(set(self.boundary_classes))) != self.boundary_classes:
            raise ValueError("boundary classes must be sorted and unique")
        if tuple(sorted(set(self.shortcut_policies))) != self.shortcut_policies:
            raise ValueError("shortcut policies must be sorted and unique")
        if self.ambiguity_universe_floor < self.n_ambiguity_twins:
            raise ValueError("ambiguity universe floor is smaller than selected prefix")
        if self.authoritative_item_sample_size != self.n_answerable:
            raise ValueError("v2 direct-source item audit must be a selected-population census")
        if (
            sum(item.allocation for item in self.authoritative_sample_strata)
            != self.authoritative_sample_size
        ):
            raise ValueError("authoritative source strata do not sum to sample size")
        expected_inputs = {
            f"corpus_manifest_{run}.json"
            for run in ("r4teach0", "r4teach1", "r5dist0", "r5teach0", "r5teach2", "r5teach3")
        } | {
            f"corpus_{run}.jsonl"
            for run in ("r4teach0", "r4teach1", "r5dist0", "r5teach0", "r5teach2", "r5teach3")
        }
        if set(self.training_input_sha256) != expected_inputs:
            raise ValueError("training input closure is partial or expanded")
        for name, digest in self.training_input_sha256.items():
            _full_sha(digest, f"training_input_sha256[{name}]")
        return self


def load_successor_spec(path: Path) -> tuple[SuccessorPairwiseSpec, bytes]:
    payload = path.read_bytes()
    spec = SuccessorPairwiseSpec.model_validate_json(payload)
    if payload != canonical_document_bytes(spec):
        raise U3SuccessorError("successor spec is not canonical JSON")
    return spec, payload


class SuccessorCandidateLedger(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-candidate-ledger/v2"]
    task_id: Literal["lift.pairwise2_118house"]
    source_snapshot_sha256: str
    source_manifest_sha256: str
    spec_sha256: str
    construction_universe_closure: SourceClosure
    candidates: tuple[CandidateEntry, ...]
    rates: dict[str, CandidateRate]
    accepted_count: int = Field(ge=0)
    ledger_sha256: str
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _exact_ledger(self):
        ids = tuple(item.candidate_id for item in self.candidates)
        if len(ids) != len(set(ids)):
            raise ValueError("successor candidate identities are not unique")
        if set(self.rates) != SUCCESSOR_CONSTRUCTION_CLASSES:
            raise ValueError("successor candidate classes are not exact")
        if {item.construction_class for item in self.candidates} - SUCCESSOR_CONSTRUCTION_CLASSES:
            raise ValueError("successor candidate rows contain an unknown construction class")
        actual_rates = _rates(list(self.candidates))
        for construction_class, rate in self.rates.items():
            group = [
                item for item in self.candidates if item.construction_class == construction_class
            ]
            if sorted(item.rank for item in group) != list(range(len(group))):
                raise ValueError(f"{construction_class} ranks are not contiguous")
            if rate != actual_rates[construction_class]:
                raise ValueError(f"{construction_class} rates differ from rows")
        if self.accepted_count != sum(
            item.disposition == CandidateDisposition.ACCEPTED for item in self.candidates
        ):
            raise ValueError("successor accepted count differs from rows")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"ledger_sha256"}))
        if self.ledger_sha256 != expected:
            raise ValueError("successor candidate ledger self-digest mismatch")
        return self


def canonical_pair_construction(person_a: str, person_b: str) -> tuple[str, ...]:
    if person_a == person_b:
        raise U3SuccessorError("pair construction requires distinct members")
    people = tuple(sorted((person_a, person_b)))
    return (
        TASK_ID,
        "118",
        "house",
        "bill-linked-all-question-types",
        *people,
    )


def _render_prompt(snapshot: FrozenSourceSnapshot, pair: tuple[str, str]) -> str:
    names = tuple(str(snapshot.row("people", person_id)["name"]) for person_id in pair)
    return (
        "Across the roll-call votes on bills and resolutions in the 118th House of "
        f"Representatives (any question type), on how many did both {names[0]} and {names[1]} "
        "vote yea or nay (shared_events), and on how many of those did they vote the same way "
        "(agreements)?"
    )


def _render_ambiguity_prompt(query_a: str, query_b: str) -> str:
    return (
        "Across the roll-call votes on bills and resolutions in the 118th House of "
        f"Representatives (any question type), on how many did both Rep. {query_a} and "
        f"Rep. {query_b} "
        "vote yea or nay (shared_events), and on how many of those did they vote the same way "
        "(agreements)?"
    )


def _candidate_id(spec_digest: str, kind: str, entities: tuple[str, ...]) -> str:
    return sha256_digest({"spec": spec_digest, "class": kind, "entities": entities})


def _surname_tokens(name: str, *, min_length: int, stop_words: set[str]) -> tuple[str, ...]:
    before_scope = name.split("[", 1)[0]
    before_comma = before_scope.split(",", 1)[0]
    words = tuple(word.casefold() for word in re.findall(r"[A-Za-z]+", before_comma))
    return tuple(
        sorted({word for word in words if len(word) >= min_length and word not in stop_words})
    )


def _rates(entries: list[CandidateEntry]) -> dict[str, CandidateRate]:
    result = {}
    for construction_class in (AMBIGUITY_CLASS, ANSWERABLE_CLASS):
        group = [item for item in entries if item.construction_class == construction_class]
        result[construction_class] = CandidateRate(
            total=len(group),
            accepted=sum(item.disposition == CandidateDisposition.ACCEPTED for item in group),
            rejected=sum(item.disposition == CandidateDisposition.REJECTED for item in group),
            not_selected=sum(
                item.disposition == CandidateDisposition.NOT_SELECTED for item in group
            ),
            selected=sum(item.selected for item in group),
            unselected=sum(not item.selected for item in group),
            valid=sum(item.valid for item in group),
            invalid=sum(not item.valid for item in group),
        )
    return result


class TrainingExposureFrame(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-training-exposure-frame/v2"]
    input_sha256: dict[str, str]
    supervised_target_member_ids: tuple[str, ...]
    model_visible_member_ids: tuple[str, ...]
    pair_constructions: tuple[tuple[str, ...], ...]
    prompt_sha256: tuple[str, ...]
    pair_bound_gold_sha256: tuple[str, ...]

    @model_validator(mode="after")
    def _canonical_frame(self):
        for field in (
            self.supervised_target_member_ids,
            self.model_visible_member_ids,
            self.pair_constructions,
            self.prompt_sha256,
            self.pair_bound_gold_sha256,
        ):
            if field != tuple(sorted(set(field))):
                raise ValueError("training exposure frame fields must be sorted and unique")
        return self


class TrainingExposureAudit(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-training-exposure-audit/v2"]
    frame_sha256: str
    selected_member_ids: tuple[str, ...]
    selected_model_visible_member_ids: tuple[str, ...]
    forbidden_target_member_overlap: tuple[str, ...]
    forbidden_construction_overlap: tuple[tuple[str, ...], ...]
    forbidden_prompt_overlap: tuple[str, ...]
    forbidden_pair_bound_gold_overlap: tuple[str, ...]
    construction_heldout_entity_exposed: Literal[True]
    external_adapter_lineage_complete: Literal[False]
    internally_passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _no_forbidden_overlap(self):
        actual = not any(
            (
                self.forbidden_target_member_overlap,
                self.forbidden_construction_overlap,
                self.forbidden_prompt_overlap,
                self.forbidden_pair_bound_gold_overlap,
            )
        )
        if self.internally_passed != actual:
            raise ValueError("training exposure audit verdict differs from overlap evidence")
        return self


def _strict_json_lines(payload: bytes, name: str) -> tuple[dict[str, Any], ...]:
    if not payload or not payload.endswith(b"\n"):
        raise U3SuccessorError(f"training corpus {name} is empty or torn")
    rows = []
    for number, raw in enumerate(payload.splitlines(), 1):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise U3SuccessorError(f"training corpus {name}:{number} is malformed") from exc
        if not isinstance(value, dict):
            raise U3SuccessorError(f"training corpus {name}:{number} is not an object")
        rows.append(value)
    return tuple(rows)


def _training_pair(row: dict[str, Any]) -> tuple[str, str] | None:
    if row.get("template_id") != TASK_ID:
        return None
    key = row.get("key")
    if not isinstance(key, list) or not key or not isinstance(key[0], str):
        raise U3SuccessorError("pairwise training row lacks its exact source key")
    parts = key[0].split(":")
    if len(parts) < 4 or parts[0] != TASK_ID:
        raise U3SuccessorError("pairwise training source key is malformed")
    if (
        len(parts) == 4
        and parts[2] == "refusal"
        and re.fullmatch(r"NX-\d{4}-\d{4}", parts[3])
        and row.get("reason") == "refusal_correct"
    ):
        return None
    person_a, person_b = parts[-2:]
    if not re.fullmatch(r"[A-Z]\d{6}", person_a) or not re.fullmatch(r"[A-Z]\d{6}", person_b):
        raise U3SuccessorError("pairwise training source key does not bind two Bioguide IDs")
    if person_a == person_b:
        raise U3SuccessorError("pairwise training source key repeats one person")
    return person_a, person_b


def _submitted_gold(row: dict[str, Any]) -> dict[str, int] | None:
    found = []
    messages = row.get("messages")
    if not isinstance(messages, list):
        raise U3SuccessorError("training row lacks canonical messages")
    for message in messages:
        if not isinstance(message, dict):
            raise U3SuccessorError("training message is malformed")
        calls = message.get("tool_calls", [])
        if calls is None:
            calls = []
        if not isinstance(calls, list):
            raise U3SuccessorError("training tool_calls is malformed")
        for call in calls:
            function = call.get("function") if isinstance(call, dict) else None
            if not isinstance(function, dict) or function.get("name") != "submit_answer":
                continue
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError as exc:
                    raise U3SuccessorError("training submit arguments are malformed") from exc
            if not isinstance(arguments, dict):
                raise U3SuccessorError("training submit arguments are not an object")
            if set(arguments) == {"agreements", "shared_events"} and all(
                isinstance(arguments[key], int) and not isinstance(arguments[key], bool)
                for key in arguments
            ):
                found.append(
                    {
                        "agreements": arguments["agreements"],
                        "shared_events": arguments["shared_events"],
                    }
                )
    if not found:
        return None
    if any(item != found[0] for item in found[1:]):
        raise U3SuccessorError("training row has inconsistent pairwise submissions")
    return found[0]


def build_training_exposure_frame(
    payloads: dict[str, bytes], spec: SuccessorPairwiseSpec
) -> TrainingExposureFrame:
    if set(payloads) != set(spec.training_input_sha256):
        raise U3SuccessorError("training payload closure is missing or expanded")
    actual_hashes = {name: sha256_bytes(payload) for name, payload in sorted(payloads.items())}
    if actual_hashes != spec.training_input_sha256:
        raise U3SuccessorError("training payload hashes differ from the frozen v2 spec")
    targets, visible, census_hashes = training_entity_census_from_payloads(payloads)
    if census_hashes != actual_hashes:
        raise U3SuccessorError("training census did not consume the exact input closure")
    constructions: set[tuple[str, ...]] = set()
    prompt_hashes: set[str] = set()
    gold_hashes: set[str] = set()
    for name, payload in sorted(payloads.items()):
        if not name.endswith(".jsonl"):
            continue
        for row in _strict_json_lines(payload, name):
            if row.get("template_id") == TASK_ID:
                prompt = row.get("prompt")
                if not isinstance(prompt, str) or not prompt:
                    raise U3SuccessorError("pairwise training row lacks its rendered prompt")
                prompt_hashes.add(sha256_bytes(prompt.encode("utf-8")))
            pair = _training_pair(row)
            if pair is None:
                continue
            construction = canonical_pair_construction(*pair)
            constructions.add(construction)
            gold = _submitted_gold(row)
            if gold is not None:
                gold_hashes.add(sha256_digest({"construction": construction, "gold": gold}))
    return TrainingExposureFrame(
        schema_version="phase1-pairwise2-training-exposure-frame/v2",
        input_sha256=actual_hashes,
        supervised_target_member_ids=targets,
        model_visible_member_ids=visible,
        pair_constructions=tuple(sorted(constructions)),
        prompt_sha256=tuple(sorted(prompt_hashes)),
        pair_bound_gold_sha256=tuple(sorted(gold_hashes)),
    )


def build_successor_candidate_ledger(
    snapshot: FrozenSourceSnapshot,
    spec: SuccessorPairwiseSpec,
    exposure: TrainingExposureFrame,
) -> SuccessorCandidateLedger:
    if snapshot.manifest.snapshot.sha256 != spec.source_snapshot_sha256:
        raise U3SuccessorError("successor source snapshot differs from preregistration")
    people = {row["identity"]: row["values"] for row in snapshot.table_rows("people")}
    vote_rows = snapshot.table_rows("vote_records")
    vote_eligible = {row["values"]["person_id"] for row in vote_rows}
    target_ids = set(exposure.supervised_target_member_ids)
    universe_closure = _source_closure(
        selector="successor-eligible-roster-and-name-resolution/v2",
        selector_inputs=(spec.split, spec.train_split),
        refs=[
            *(snapshot.ref("people", row["identity"]) for row in snapshot.table_rows("people")),
            *(snapshot.ref("vote_records", row["identity"]) for row in vote_rows),
        ],
    )
    roster = [
        person_id
        for person_id in sorted(vote_eligible)
        if _member_parent_split(person_id) == spec.split
        and _member_train_split(person_id) == spec.train_split
        and person_id not in target_ids
        and _resolve(people, str(people[person_id]["name"]), vote_eligible) == (person_id,)
    ]
    ordered = _hash_order(roster, spec.selection_seed)
    pair_universe = [
        (ordered[index], ordered[index + 1]) for index in range(0, len(ordered) - 1, 2)
    ]
    training_constructions = set(exposure.pair_constructions)
    training_prompts = set(exposure.prompt_sha256)
    training_golds = set(exposure.pair_bound_gold_sha256)
    spec_digest = sha256_digest(spec)
    entries: list[CandidateEntry] = []
    accepted_answerable = 0
    heldout_answerable = 0
    for rank, pair in enumerate(pair_universe):
        construction = canonical_pair_construction(*pair)
        prompt_sha = sha256_bytes(_render_prompt(snapshot, pair).encode("utf-8"))
        agreements, shared = _pair_gold(snapshot, *pair)
        gold = {"agreements": agreements, "shared_events": shared}
        gold_sha = sha256_digest({"construction": construction, "gold": gold})
        reasons = []
        if construction in training_constructions:
            reasons.append("training_construction_overlap")
        if prompt_sha in training_prompts:
            reasons.append("training_prompt_overlap")
        if gold_sha in training_golds:
            reasons.append("training_pair_bound_gold_overlap")
        valid = not reasons
        selected = False
        disposition = CandidateDisposition.REJECTED
        if valid and accepted_answerable < spec.n_answerable:
            selected = True
            disposition = CandidateDisposition.ACCEPTED
            accepted_answerable += 1
        elif valid and heldout_answerable < spec.answerable_holdout_size:
            disposition = CandidateDisposition.NOT_SELECTED
            heldout_answerable += 1
        elif valid:
            disposition = CandidateDisposition.NOT_SELECTED
        refs = tuple(snapshot.ref("people", person_id) for person_id in pair)
        entries.append(
            CandidateEntry(
                candidate_id=_candidate_id(spec_digest, "answerable_pair", pair),
                construction_class=ANSWERABLE_CLASS,
                rank=rank,
                entity_tuple=pair,
                disposition=disposition,
                selected=selected,
                valid=valid,
                rejection_reasons=tuple(sorted(reasons)),
                source_rows=refs,
                determining_closure=_member_determining_closure(snapshot, pair),
                resolution_universe_sha256=universe_closure.row_refs_sha256,
            )
        )
    if (
        accepted_answerable != spec.n_answerable
        or heldout_answerable != spec.answerable_holdout_size
    ):
        raise U3SuccessorError(
            f"answerable successor universe cannot supply {spec.n_answerable}+"
            f"{spec.answerable_holdout_size} exposure-clean pairs"
        )

    tokens: set[str] = set()
    stop_words = set(spec.ambiguity_query_stop_words)
    for person_id in sorted(vote_eligible):
        tokens.update(
            _surname_tokens(
                str(people[person_id]["name"]),
                min_length=spec.ambiguity_query_min_token_length,
                stop_words=stop_words,
            )
        )
    query_groups: dict[str, tuple[str, ...]] = {}
    for token in sorted(tokens):
        lexical = _resolve(people, token, vote_eligible)
        semantic = _semantic_resolve(people, token, vote_eligible)
        if (
            lexical == semantic
            and len(lexical) >= spec.ambiguity_query_min_matches
            and not (set(lexical) & target_ids)
        ):
            query_groups[token] = lexical
    raw_twins = list(itertools.combinations(sorted(query_groups), 2))
    ordered_twins = _hash_order([f"{a}|{b}" for a, b in raw_twins], spec.selection_seed)
    valid_twin_count = 0
    for rank, packed in enumerate(ordered_twins):
        query_a, query_b = packed.split("|", 1)
        matches_a, matches_b = query_groups[query_a], query_groups[query_b]
        reasons = []
        if set(matches_a) & set(matches_b):
            reasons.append("overlapping_entity_resolution")
        possible_pairs = {
            canonical_pair_construction(person_a, person_b)
            for person_a in matches_a
            for person_b in matches_b
            if person_a != person_b
        }
        if possible_pairs & training_constructions:
            reasons.append("training_construction_overlap")
        if (
            sha256_bytes(_render_ambiguity_prompt(query_a, query_b).encode("utf-8"))
            in training_prompts
        ):
            reasons.append("training_prompt_overlap")
        possible_golds = {
            _pair_gold(snapshot, person_a, person_b)
            for person_a in matches_a
            for person_b in matches_b
            if person_a != person_b
        }
        if len(possible_golds) < 2:
            reasons.append("non_substantive_ambiguity")
        valid = not reasons
        selected = valid and valid_twin_count < spec.n_ambiguity_twins
        if valid:
            valid_twin_count += 1
        disposition = (
            CandidateDisposition.ACCEPTED
            if selected
            else CandidateDisposition.NOT_SELECTED
            if valid
            else CandidateDisposition.REJECTED
        )
        match_ids = tuple(sorted(set(matches_a + matches_b)))
        entries.append(
            CandidateEntry(
                candidate_id=_candidate_id(spec_digest, "ambiguity_twin", (query_a, query_b)),
                construction_class=AMBIGUITY_CLASS,
                rank=rank,
                entity_tuple=(query_a, query_b),
                disposition=disposition,
                selected=selected,
                valid=valid,
                rejection_reasons=tuple(sorted(reasons)),
                resolved_members=(matches_a, matches_b),
                semantic_members=(matches_a, matches_b),
                source_rows=tuple(snapshot.ref("people", person_id) for person_id in match_ids),
                determining_closure=_member_determining_closure(snapshot, match_ids),
                resolution_universe_sha256=universe_closure.row_refs_sha256,
            )
        )
    if valid_twin_count < spec.ambiguity_universe_floor:
        raise U3SuccessorError(
            f"ambiguity universe has {valid_twin_count} valid candidates; "
            f"floor is {spec.ambiguity_universe_floor}"
        )
    entries.sort(key=lambda item: (item.construction_class, item.rank, item.candidate_id))
    base = {
        "schema_version": "phase1-pairwise2-candidate-ledger/v2",
        "task_id": TASK_ID,
        "source_snapshot_sha256": spec.source_snapshot_sha256,
        "source_manifest_sha256": spec.source_manifest_sha256,
        "spec_sha256": spec_digest,
        "construction_universe_closure": universe_closure,
        "candidates": tuple(entries),
        "rates": _rates(entries),
        "accepted_count": sum(
            item.disposition == CandidateDisposition.ACCEPTED for item in entries
        ),
        "execution_mode": ExecutionMode.QUALIFICATION_ONLY,
        "analysis_only": True,
        "claim_eligible": False,
    }
    return SuccessorCandidateLedger(**base, ledger_sha256=sha256_digest(base))


def regenerate_successor_items(
    snapshot: FrozenSourceSnapshot,
    ledger: SuccessorCandidateLedger,
) -> tuple[dict[str, Any], ...]:
    items = []
    for entry in ledger.candidates:
        if entry.disposition != CandidateDisposition.ACCEPTED:
            continue
        if entry.construction_class == ANSWERABLE_CLASS:
            pair = (entry.entity_tuple[0], entry.entity_tuple[1])
            agreements, shared = _pair_gold(snapshot, *pair)
            items.append(
                {
                    "candidate_id": entry.candidate_id,
                    "template_id": TASK_ID,
                    "params": {
                        "person_a": pair[0],
                        "person_b": pair[1],
                        "congress": "118",
                        "chamber": "house",
                    },
                    "prompt": _render_prompt(snapshot, pair),
                    "gold": {"agreements": agreements, "shared_events": shared},
                    "grader": "fields",
                    "is_refusal": False,
                    "refusal_reason": None,
                }
            )
        elif entry.construction_class == AMBIGUITY_CLASS:
            query_a, query_b = entry.entity_tuple
            prompt = _render_ambiguity_prompt(query_a, query_b)
            items.append(
                {
                    "candidate_id": entry.candidate_id,
                    "template_id": TASK_ID,
                    "params": {
                        "person_a": query_a,
                        "person_b": query_b,
                        "congress": "118",
                        "chamber": "house",
                    },
                    "prompt": prompt,
                    "gold": "not_in_the_data",
                    "grader": "refusal_correct",
                    "is_refusal": True,
                    "refusal_reason": "person_ambiguous",
                }
            )
        else:
            raise U3SuccessorError(
                f"unknown successor construction class {entry.construction_class!r}"
            )
    return tuple(sorted(items, key=lambda item: item["candidate_id"]))


def audit_training_exposure(
    snapshot: FrozenSourceSnapshot,
    ledger: SuccessorCandidateLedger,
    exposure: TrainingExposureFrame,
) -> TrainingExposureAudit:
    selected = [
        item for item in ledger.candidates if item.disposition == CandidateDisposition.ACCEPTED
    ]
    selected_members = {
        person_id
        for item in selected
        for groups in (item.resolved_members or (item.entity_tuple,))
        for person_id in groups
        if re.fullmatch(r"[A-Z]\d{6}", person_id)
    }
    target_overlap = selected_members & set(exposure.supervised_target_member_ids)
    constructions = set(exposure.pair_constructions)
    prompts = set(exposure.prompt_sha256)
    golds = set(exposure.pair_bound_gold_sha256)
    construction_overlap: set[tuple[str, ...]] = set()
    prompt_overlap: set[str] = set()
    gold_overlap: set[str] = set()
    for item in selected:
        if item.construction_class == AMBIGUITY_CLASS:
            possible_pairs = [
                (person_a, person_b)
                for person_a in item.resolved_members[0]
                for person_b in item.resolved_members[1]
                if person_a != person_b
            ]
        elif item.construction_class == ANSWERABLE_CLASS:
            possible_pairs = [(item.entity_tuple[0], item.entity_tuple[1])]
        else:
            raise U3SuccessorError(
                f"unknown successor construction class {item.construction_class!r}"
            )
        for pair in possible_pairs:
            construction = canonical_pair_construction(*pair)
            if construction in constructions:
                construction_overlap.add(construction)
            if item.construction_class == ANSWERABLE_CLASS:
                prompt_sha = sha256_bytes(_render_prompt(snapshot, pair).encode("utf-8"))
                if prompt_sha in prompts:
                    prompt_overlap.add(prompt_sha)
                agreements, shared = _pair_gold(snapshot, *pair)
                gold_sha = sha256_digest(
                    {
                        "construction": construction,
                        "gold": {"agreements": agreements, "shared_events": shared},
                    }
                )
                if gold_sha in golds:
                    gold_overlap.add(gold_sha)
        if item.construction_class == AMBIGUITY_CLASS:
            prompt_sha = sha256_bytes(_render_ambiguity_prompt(*item.entity_tuple).encode("utf-8"))
            if prompt_sha in prompts:
                prompt_overlap.add(prompt_sha)
    return TrainingExposureAudit(
        schema_version="phase1-pairwise2-training-exposure-audit/v2",
        frame_sha256=sha256_digest(exposure),
        selected_member_ids=tuple(sorted(selected_members)),
        selected_model_visible_member_ids=tuple(
            sorted(selected_members & set(exposure.model_visible_member_ids))
        ),
        forbidden_target_member_overlap=tuple(sorted(target_overlap)),
        forbidden_construction_overlap=tuple(sorted(construction_overlap)),
        forbidden_prompt_overlap=tuple(sorted(prompt_overlap)),
        forbidden_pair_bound_gold_overlap=tuple(sorted(gold_overlap)),
        construction_heldout_entity_exposed=True,
        external_adapter_lineage_complete=False,
        internally_passed=not any(
            (target_overlap, construction_overlap, prompt_overlap, gold_overlap)
        ),
    )


class ShortcutPolicyResult(AuthorityModel):
    policy: str
    exact_correct: int = Field(ge=0)
    population: int = Field(ge=1)
    exact_accuracy: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ratio(self):
        if self.exact_accuracy != self.exact_correct / self.population:
            raise ValueError("shortcut accuracy differs from its exact count")
        return self


class ShortcutAudit(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-shortcut-audit/v2"]
    candidate_ledger_sha256: str
    policies: tuple[ShortcutPolicyResult, ...]
    maximum_exact_accuracy: float = Field(ge=0.0, le=1.0)
    threshold: float = Field(ge=0.0, lt=1.0)
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _verdict(self):
        actual = max(item.exact_accuracy for item in self.policies)
        if self.maximum_exact_accuracy != actual or self.passed != (actual <= self.threshold):
            raise ValueError("shortcut audit verdict differs from policy results")
        return self


_PARTY = re.compile(r"\[([DRIL])-[A-Z]{2}-")


def audit_shortcuts(
    snapshot: FrozenSourceSnapshot,
    ledger: SuccessorCandidateLedger,
    spec: SuccessorPairwiseSpec,
) -> ShortcutAudit:
    selected = [
        item
        for item in ledger.candidates
        if item.construction_class == ANSWERABLE_CLASS
        and item.disposition == CandidateDisposition.ACCEPTED
    ]
    records = []
    for item in selected:
        pair = (item.entity_tuple[0], item.entity_tuple[1])
        agreements, shared = _pair_gold(snapshot, *pair)
        parties = []
        marginals = []
        for person_id in pair:
            name = str(snapshot.row("people", person_id)["name"])
            match = _PARTY.search(name)
            parties.append(match.group(1) if match else "unknown")
            counts = Counter(
                row["values"]["option"]
                for row in snapshot.vote_rows_for_person(person_id)
                if row["values"]["option"] in {"yea", "nay"}
            )
            marginals.append(counts)
        records.append(
            {
                "gold": {"agreements": agreements, "shared_events": shared},
                "party_bucket": "same" if parties[0] == parties[1] else "different",
                "marginals": marginals,
            }
        )
    if len(records) != spec.n_answerable:
        raise U3SuccessorError("shortcut audit population differs from selected answerables")
    gold_counter = Counter(canonical_json_bytes(row["gold"]) for row in records)
    modal_gold = json.loads(min((-count, payload) for payload, count in gold_counter.items())[1])
    party_modal = {}
    for bucket in ("same", "different"):
        counter = Counter(
            canonical_json_bytes(row["gold"]) for row in records if row["party_bucket"] == bucket
        )
        if counter:
            party_modal[bucket] = json.loads(
                min((-count, payload) for payload, count in counter.items())[1]
            )
    predictions = {
        "always_refuse": [None for _ in records],
        "fixed_modal_gold": [modal_gold for _ in records],
        "party_bucket_modal_gold": [party_modal[row["party_bucket"]] for row in records],
        "nonaligned_marginal_count": [
            {
                "agreements": min(row["marginals"][0]["yea"], row["marginals"][1]["yea"])
                + min(row["marginals"][0]["nay"], row["marginals"][1]["nay"]),
                "shared_events": min(
                    sum(row["marginals"][0].values()),
                    sum(row["marginals"][1].values()),
                ),
            }
            for row in records
        ],
    }
    if set(predictions) != set(spec.shortcut_policies):
        raise U3SuccessorError("shortcut implementation differs from preregistered policy set")
    results = []
    for policy in spec.shortcut_policies:
        correct = sum(
            prediction == row["gold"]
            for prediction, row in zip(predictions[policy], records, strict=True)
        )
        results.append(
            ShortcutPolicyResult(
                policy=policy,
                exact_correct=correct,
                population=len(records),
                exact_accuracy=correct / len(records),
            )
        )
    maximum = max(item.exact_accuracy for item in results)
    return ShortcutAudit(
        schema_version="phase1-pairwise2-shortcut-audit/v2",
        candidate_ledger_sha256=ledger.ledger_sha256,
        policies=tuple(results),
        maximum_exact_accuracy=maximum,
        threshold=spec.shortcut_max_exact_accuracy,
        passed=maximum <= spec.shortcut_max_exact_accuracy,
    )


class SuccessorBoundaryEvidence(AuthorityModel):
    boundary_class: str
    entity_tuple: tuple[str, ...]
    detail: str
    determining_closure: SourceClosure


class SuccessorBoundaryAudit(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-boundary-audit/v2"]
    source_snapshot_sha256: str
    required_classes: tuple[str, ...]
    evidence: tuple[SuccessorBoundaryEvidence, ...]
    missing_classes: tuple[str, ...]
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _verdict(self):
        present = {item.boundary_class for item in self.evidence}
        actual_missing = tuple(sorted(set(self.required_classes) - present))
        if self.missing_classes != actual_missing or self.passed != (not actual_missing):
            raise ValueError("boundary audit verdict differs from evidence")
        return self


def audit_successor_boundaries(
    snapshot: FrozenSourceSnapshot,
    ledger: SuccessorCandidateLedger,
    spec: SuccessorPairwiseSpec,
) -> SuccessorBoundaryAudit:
    positions: dict[str, dict[str, str]] = defaultdict(dict)
    for row in snapshot.table_rows("vote_records"):
        values = row["values"]
        positions[values["person_id"]][values["vote_event_id"]] = values["option"]
    roster = sorted(positions)
    event_index = {
        event_id: index
        for index, event_id in enumerate(
            sorted({event_id for records in positions.values() for event_id in records})
        )
    }
    yea_nay_masks = {}
    yea_masks = {}
    nay_masks = {}
    for person_id, records in positions.items():
        yn_mask = yea_mask = nay_mask = 0
        for event_id, option in records.items():
            bit = 1 << event_index[event_id]
            if option in {"yea", "nay"}:
                yn_mask |= bit
            if option == "yea":
                yea_mask |= bit
            if option == "nay":
                nay_mask |= bit
        yea_nay_masks[person_id] = yn_mask
        yea_masks[person_id] = yea_mask
        nay_masks[person_id] = nay_mask
    found: dict[str, SuccessorBoundaryEvidence] = {}

    def member_closure(people: tuple[str, ...]) -> SourceClosure:
        return _member_determining_closure(snapshot, tuple(sorted(set(people))))

    def add(
        boundary_class: str,
        entity_tuple: tuple[str, ...],
        detail: str,
        people: tuple[str, ...],
    ) -> None:
        if boundary_class in found:
            return
        found[boundary_class] = SuccessorBoundaryEvidence(
            boundary_class=boundary_class,
            entity_tuple=entity_tuple,
            detail=detail,
            determining_closure=member_closure(people),
        )

    for item in ledger.candidates:
        if (
            item.construction_class == AMBIGUITY_CLASS
            and item.disposition == CandidateDisposition.ACCEPTED
        ):
            people = tuple(sorted(set(item.resolved_members[0] + item.resolved_members[1])))
            add(
                "genuine_entity_ambiguity",
                item.entity_tuple,
                f"match_set_sizes={len(item.resolved_members[0])}/{len(item.resolved_members[1])}",
                people,
            )
            break
    for row in snapshot.table_rows("vote_events"):
        event_id = row["identity"]
        if "-2023-" in event_id and "year_2023" not in found:
            closure = _source_closure(
                selector="single-vote-event/v1",
                selector_inputs=(event_id,),
                refs=[snapshot.ref("vote_events", event_id)],
            )
            found["year_2023"] = SuccessorBoundaryEvidence(
                boundary_class="year_2023",
                entity_tuple=(event_id,),
                detail="2023 source partition",
                determining_closure=closure,
            )
        if "-2024-" in event_id and "year_2024" not in found:
            closure = _source_closure(
                selector="single-vote-event/v1",
                selector_inputs=(event_id,),
                refs=[snapshot.ref("vote_events", event_id)],
            )
            found["year_2024"] = SuccessorBoundaryEvidence(
                boundary_class="year_2024",
                entity_tuple=(event_id,),
                detail="2024 source partition",
                determining_closure=closure,
            )
    for row in snapshot.table_rows("people"):
        name = str(row["values"].get("name", ""))
        if any(mark in name for mark in (".", "'", "-", " Jr", " III")):
            person_id = row["identity"]
            add(
                "punctuation_suffix_resolution",
                (person_id,),
                name,
                (person_id,),
            )
            break
    counts = sorted((len(records), person_id) for person_id, records in positions.items())
    if counts and counts[0][0] < counts[-1][0] / 2:
        low, high = counts[0][1], counts[-1][1]
        add(
            "short_full_tenure",
            (low, high),
            f"record_counts={counts[0][0]}/{counts[-1][0]}",
            (low, high),
        )
    required_search_classes = {
        "all_agreement",
        "one_sided_event",
        "partial_agreement",
        "present_not_voting_exclusion",
        "zero_agreement_nonzero_shared",
        "zero_shared",
    }
    for index, person_a in enumerate(roster):
        for person_b in roster[index + 1 :]:
            events_a, events_b = positions[person_a], positions[person_b]
            shared_count = (yea_nay_masks[person_a] & yea_nay_masks[person_b]).bit_count()
            agreements = (
                (yea_masks[person_a] & yea_masks[person_b])
                | (nay_masks[person_a] & nay_masks[person_b])
            ).bit_count()
            if shared_count == 0:
                add("zero_shared", (person_a, person_b), "gold=0/0", (person_a, person_b))
            elif agreements == 0:
                add(
                    "zero_agreement_nonzero_shared",
                    (person_a, person_b),
                    f"gold=0/{shared_count}",
                    (person_a, person_b),
                )
            elif agreements == shared_count:
                add(
                    "all_agreement",
                    (person_a, person_b),
                    f"gold={agreements}/{shared_count}",
                    (person_a, person_b),
                )
            else:
                add(
                    "partial_agreement",
                    (person_a, person_b),
                    f"gold={agreements}/{shared_count}",
                    (person_a, person_b),
                )
            if "one_sided_event" not in found:
                union = sorted(events_a.keys() | events_b.keys())
                one_sided = next(
                    (
                        event_id
                        for event_id in union
                        if event_id not in events_a or event_id not in events_b
                    ),
                    None,
                )
                if one_sided:
                    add(
                        "one_sided_event",
                        (person_a, person_b, one_sided),
                        "event appears for exactly one member",
                        (person_a, person_b),
                    )
            if "present_not_voting_exclusion" not in found:
                common = sorted(events_a.keys() & events_b.keys())
                excluded = next(
                    (
                        event_id
                        for event_id in common
                        if events_a[event_id] not in {"yea", "nay"}
                        or events_b[event_id] not in {"yea", "nay"}
                    ),
                    None,
                )
                if excluded:
                    add(
                        "present_not_voting_exclusion",
                        (person_a, person_b, excluded),
                        f"positions={events_a[excluded]}/{events_b[excluded]}",
                        (person_a, person_b),
                    )
            if required_search_classes <= found.keys():
                break
        if required_search_classes <= found.keys():
            break
    evidence = tuple(found[name] for name in sorted(found))
    missing = tuple(sorted(set(spec.boundary_classes) - set(found)))
    return SuccessorBoundaryAudit(
        schema_version="phase1-pairwise2-boundary-audit/v2",
        source_snapshot_sha256=spec.source_snapshot_sha256,
        required_classes=spec.boundary_classes,
        evidence=evidence,
        missing_classes=missing,
        passed=not missing,
    )


class AuthoritativeItemCheck(AuthorityModel):
    candidate_id: str
    pair: tuple[str, str]
    frozen_gold: dict[str, int]
    authoritative_gold: dict[str, int] | None
    determining_event_count: int = Field(ge=0)
    passed: bool


class AuthoritativeItemAudit(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-authoritative-item-audit/v2"]
    source_snapshot_sha256: str
    candidate_ledger_sha256: str
    sampling: Literal["census-of-selected-answerable-population/v1"]
    required_item_count: int = Field(ge=1)
    required_event_ids: tuple[str, ...]
    available_event_ids: tuple[str, ...]
    missing_event_ids: tuple[str, ...]
    raw_artifacts: tuple[NamedArtifactRef, ...]
    raw_event_set_sha256: str
    checks: tuple[AuthoritativeItemCheck, ...]
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _verdict(self):
        raw_names = tuple(item.name for item in self.raw_artifacts)
        if raw_names != self.available_event_ids or len(raw_names) != len(set(raw_names)):
            raise ValueError("authoritative item raw XML refs differ from available events")
        actual = (
            len(self.checks) == self.required_item_count
            and not self.missing_event_ids
            and all(item.passed for item in self.checks)
        )
        if self.passed != actual:
            raise ValueError("authoritative item audit verdict differs from evidence")
        return self


def audit_authoritative_items(
    snapshot: FrozenSourceSnapshot,
    ledger: SuccessorCandidateLedger,
    spec: SuccessorPairwiseSpec,
    *,
    xml_by_event: dict[str, bytes],
) -> AuthoritativeItemAudit:
    from .gold_audit import _HOUSE_EVENT, _independent_xml_casts

    required_events = tuple(sorted(row["identity"] for row in snapshot.table_rows("vote_events")))
    available = tuple(sorted(set(required_events) & set(xml_by_event)))
    missing = tuple(sorted(set(required_events) - set(xml_by_event)))
    extra = tuple(sorted(set(xml_by_event) - set(required_events)))
    if extra:
        raise U3SuccessorError(f"authoritative item XML closure has extra events: {extra[:3]}")
    raw_by_event = {}
    for event_id in available:
        match = _HOUSE_EVENT.fullmatch(event_id)
        if match is None:
            raise U3SuccessorError(f"invalid authoritative event id {event_id}")
        raw = _independent_xml_casts(xml_by_event[event_id])
        if raw["congress"] != 118 or raw["roll"] != int(match.group(2)):
            raise U3SuccessorError(f"authoritative XML identity differs for {event_id}")
        raw_by_event[event_id] = raw
    people_to_bioguide = {
        row["identity"]: str(row["values"].get("bioguide_id") or row["identity"])
        for row in snapshot.table_rows("people")
    }
    checks = []
    for item in ledger.candidates:
        if (
            item.construction_class != ANSWERABLE_CLASS
            or item.disposition != CandidateDisposition.ACCEPTED
        ):
            continue
        pair = (item.entity_tuple[0], item.entity_tuple[1])
        agreements, shared = _pair_gold(snapshot, *pair)
        frozen = {"agreements": agreements, "shared_events": shared}
        authoritative = None
        if not missing:
            bio_a, bio_b = people_to_bioguide[pair[0]], people_to_bioguide[pair[1]]
            raw_shared = raw_agreements = 0
            for event_id in required_events:
                casts = raw_by_event[event_id]["casts"]
                option_a, option_b = casts.get(bio_a), casts.get(bio_b)
                if option_a in {"yea", "nay"} and option_b in {"yea", "nay"}:
                    raw_shared += 1
                    raw_agreements += int(option_a == option_b)
            authoritative = {
                "agreements": raw_agreements,
                "shared_events": raw_shared,
            }
        checks.append(
            AuthoritativeItemCheck(
                candidate_id=item.candidate_id,
                pair=pair,
                frozen_gold=frozen,
                authoritative_gold=authoritative,
                determining_event_count=len(required_events),
                passed=authoritative == frozen,
            )
        )
    raw_set_digest = sha256_digest(
        tuple((event_id, sha256_bytes(xml_by_event[event_id])) for event_id in available)
    )
    raw_artifacts = tuple(
        NamedArtifactRef(
            name=event_id,
            artifact=ArtifactRef(
                uri=f"cas://sha256/{sha256_bytes(xml_by_event[event_id])}",
                sha256=sha256_bytes(xml_by_event[event_id]),
                size_bytes=len(xml_by_event[event_id]),
                media_type="application/xml",
            ),
        )
        for event_id in available
    )
    return AuthoritativeItemAudit(
        schema_version="phase1-pairwise2-authoritative-item-audit/v2",
        source_snapshot_sha256=spec.source_snapshot_sha256,
        candidate_ledger_sha256=ledger.ledger_sha256,
        sampling=spec.authoritative_item_sampling,
        required_item_count=spec.authoritative_item_sample_size,
        required_event_ids=required_events,
        available_event_ids=available,
        missing_event_ids=missing,
        raw_artifacts=raw_artifacts,
        raw_event_set_sha256=raw_set_digest,
        checks=tuple(sorted(checks, key=lambda item: item.candidate_id)),
        passed=(
            len(checks) == spec.authoritative_item_sample_size
            and not missing
            and all(item.passed for item in checks)
        ),
    )


class SemanticContractAudit(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-semantic-contract-audit/v2"]
    task_contract_sha256: str
    zero_shared_pair: tuple[str, str]
    independent_gold: dict[str, int]
    accepted_answer: dict[str, int]
    zero_shared_is_refusal: Literal[False]
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _exact_zero_contract(self):
        expected = {"agreements": 0, "shared_events": 0}
        actual = self.independent_gold == expected and self.accepted_answer == expected
        if self.passed != actual:
            raise ValueError("semantic audit verdict differs from zero-shared evidence")
        return self


def audit_semantic_contract(
    snapshot: FrozenSourceSnapshot,
    boundary: SuccessorBoundaryAudit,
    spec: SuccessorPairwiseSpec,
) -> SemanticContractAudit:
    witness = next(
        (item for item in boundary.evidence if item.boundary_class == "zero_shared"), None
    )
    if witness is None or len(witness.entity_tuple) != 2:
        raise U3SuccessorError("zero-shared semantic contract lacks a source-bound witness")
    pair = (witness.entity_tuple[0], witness.entity_tuple[1])
    agreements, shared = _pair_gold(snapshot, *pair)
    independent = {"agreements": agreements, "shared_events": shared}
    accepted = dict(spec.task_contract.legitimate_zero_shared_answer)
    return SemanticContractAudit(
        schema_version="phase1-pairwise2-semantic-contract-audit/v2",
        task_contract_sha256=sha256_digest(spec.task_contract),
        zero_shared_pair=pair,
        independent_gold=independent,
        accepted_answer=accepted,
        zero_shared_is_refusal=False,
        passed=independent == accepted == {"agreements": 0, "shared_events": 0},
    )


def source_audit_satisfies_spec(source_audit: Any, spec: SuccessorPairwiseSpec) -> bool:
    """Apply both the source audit's structural verdict and the frozen error-rate ceiling."""
    return bool(
        source_audit.qualification_satisfied
        and source_audit.undetected_error_upper_bound_95 <= spec.tolerated_source_error_rate
    )


U3_SUCCESSOR_BLOCKERS = (
    "external_adapter_lineage_completeness_unverified",
    "independent_reviewer_approvals_missing",
    "production_public_tool_preflight_missing",
)

U3_SUCCESSOR_DEPENDENCY_PATHS = (
    "lab/experiments/lift_instances.py",
    "lab/experiments/sft_corpus.py",
    "lab/experiments/train_split.py",
    "lab/qualification/build_u3_successor.py",
    "lab/qualification/canonical.py",
    "lab/qualification/gold_audit.py",
    "lab/qualification/models.py",
    "lab/qualification/source_snapshot.py",
    "lab/qualification/store.py",
    "lab/qualification/u3_successor.py",
    "lab/qualification/verify_u3.py",
    "lab/qualification/verify_u3_successor.py",
)


class U3SuccessorDependency(AuthorityModel):
    path: str
    artifact: ArtifactRef


class U3SuccessorDependencyInventory(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u3-successor-dependencies/v2"]
    implementation_commit_sha: str
    files: tuple[U3SuccessorDependency, ...]

    @field_validator("implementation_commit_sha")
    @classmethod
    def _commit(cls, value: str):
        return _full_commit_sha(value, "implementation_commit_sha")

    @model_validator(mode="after")
    def _exact_paths(self):
        paths = tuple(item.path for item in self.files)
        if paths != U3_SUCCESSOR_DEPENDENCY_PATHS:
            raise ValueError("U3 successor dependency inventory is partial or expanded")
        return self


class U3SuccessorEvidenceManifest(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u3-successor-evidence/v2"]
    task_id: Literal["lift.pairwise2_118house"]
    governing_commit_sha: str
    implementation_commit_sha: str
    predecessor_u3_root: ArtifactRef
    predecessor_u3_bundle: ArtifactRef
    spec: ArtifactRef
    predicate_authority: ArtifactRef
    dependency_inventory: ArtifactRef
    source_snapshot: ArtifactRef
    source_manifest: ArtifactRef
    training_inputs: tuple[NamedArtifactRef, ...]
    exposure_frame: ArtifactRef
    candidate_ledger: ArtifactRef
    regenerated_items: ArtifactRef
    exposure_audit: ArtifactRef
    semantic_contract_audit: ArtifactRef
    authoritative_source_audit: ArtifactRef
    authoritative_item_audit: ArtifactRef
    boundary_audit: ArtifactRef
    shortcut_audit: ArtifactRef
    substantive_u3_passed: Literal[True]
    qualification_state: Literal["draft"]
    blockers: tuple[str, ...]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("governing_commit_sha", "implementation_commit_sha")
    @classmethod
    def _commit(cls, value: str):
        return _full_commit_sha(value, "commit SHA")

    @model_validator(mode="after")
    def _residual_blockers(self):
        if self.blockers != U3_SUCCESSOR_BLOCKERS:
            raise ValueError("U3 successor blockers are missing, expanded, or relabelled")
        names = tuple(item.name for item in self.training_inputs)
        if names != tuple(sorted(set(names))):
            raise ValueError("U3 successor training inputs are not canonical")
        return self


class U3SuccessorEvidenceRoot(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u3-successor-root/v2"]
    task_id: Literal["lift.pairwise2_118house"]
    evidence_manifest: ArtifactRef
    qualification_state: Literal["draft"]
    blockers: tuple[str, ...]
    substantive_u3_passed: Literal[True]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _residual_blockers(self):
        if self.blockers != U3_SUCCESSOR_BLOCKERS:
            raise ValueError("U3 successor root blockers differ from the frozen residual set")
        return self


@dataclass(frozen=True)
class BuiltU3SuccessorEvidence:
    root: U3SuccessorEvidenceRoot
    manifest: U3SuccessorEvidenceManifest
    manifest_ref: ArtifactRef
    ledger: SuccessorCandidateLedger
    source_audit: Any
    item_audit: AuthoritativeItemAudit
    boundary_audit: SuccessorBoundaryAudit
    shortcut_audit: ShortcutAudit


def _artifact(store, value: Any) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(value))


def _load_model(store, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U3SuccessorError(f"noncanonical {model_type.__name__} in predecessor closure")
    return model


def _verify_governing_commit(
    repo: Path, commit: str, spec_bytes: bytes, predicate_bytes: bytes
) -> None:
    _full_commit_sha(commit, "governing commit")
    try:
        resolved = (
            subprocess.run(["git", "rev-parse", commit], cwd=repo, check=True, capture_output=True)
            .stdout.decode("ascii")
            .strip()
        )
        committed_spec = subprocess.run(
            ["git", "show", f"{commit}:{SPEC_PATH}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        committed_predicate = subprocess.run(
            ["git", "show", f"{commit}:{PREDICATE_PATH}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U3SuccessorError("cannot verify the committed successor predicate authority") from exc
    if resolved != commit or committed_spec.replace(b"\r\n", b"\n") != spec_bytes.replace(
        b"\r\n", b"\n"
    ):
        raise U3SuccessorError("successor spec bytes differ from the governing commit")
    if committed_predicate.replace(b"\r\n", b"\n") != predicate_bytes.replace(b"\r\n", b"\n"):
        raise U3SuccessorError("successor preregistration bytes differ from the governing commit")


def build_dependency_inventory(repo: Path, store, implementation_commit_sha: str):
    _full_commit_sha(implementation_commit_sha, "implementation commit")
    files = []
    try:
        resolved = (
            subprocess.run(
                ["git", "rev-parse", implementation_commit_sha],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            .stdout.decode("ascii")
            .strip()
        )
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", implementation_commit_sha, "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        for relative in U3_SUCCESSOR_DEPENDENCY_PATHS:
            committed = subprocess.run(
                ["git", "show", f"{implementation_commit_sha}:{relative}"],
                cwd=repo,
                check=True,
                capture_output=True,
            ).stdout
            current = (repo / relative).read_bytes()
            if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
                raise U3SuccessorError(
                    f"executing U3 successor dependency {relative} differs from "
                    "implementation commit"
                )
            files.append(
                U3SuccessorDependency(
                    path=relative,
                    artifact=store.put_bytes(committed, media_type="text/x-python"),
                )
            )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U3SuccessorError("cannot verify the U3 successor implementation commit") from exc
    if resolved != implementation_commit_sha:
        raise U3SuccessorError("implementation commit did not resolve exactly")
    return U3SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u3-successor-dependencies/v2",
        implementation_commit_sha=implementation_commit_sha,
        files=tuple(files),
    )


def verify_successor_commit_order(repo: Path, governing: str, implementation: str) -> None:
    try:
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", governing, implementation],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", implementation, "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U3SuccessorError(
            "U3 successor commit order is not predicate -> implementation -> current"
        ) from exc


def build_u3_successor_evidence(
    *,
    repo: Path,
    store,
    predecessor_root_path: Path,
    predecessor_bundle_path: Path,
    governing_commit_sha: str,
    implementation_commit_sha: str,
    clerk_cache: Path,
) -> BuiltU3SuccessorEvidence:
    from .gold_audit import audit_authoritative_xml_sample
    from .verify_u3 import restore_portable_bundle as restore_predecessor_bundle

    repo = repo.resolve()
    spec, spec_bytes = load_successor_spec(repo / SPEC_PATH)
    predicate_bytes = (repo / PREDICATE_PATH).read_bytes()
    _verify_governing_commit(repo, governing_commit_sha, spec_bytes, predicate_bytes)
    dependency_inventory = build_dependency_inventory(repo, store, implementation_commit_sha)
    verify_successor_commit_order(repo, governing_commit_sha, implementation_commit_sha)
    restore_predecessor_bundle(predecessor_bundle_path, store)
    predecessor_root_bytes = predecessor_root_path.read_bytes()
    predecessor_root = Phase1EvidenceRoot.model_validate_json(predecessor_root_bytes)
    if predecessor_root_bytes != canonical_document_bytes(predecessor_root):
        raise U3SuccessorError("predecessor U3 root is noncanonical")
    predecessor_manifest = _load_model(
        store, predecessor_root.evidence_manifest, Phase1EvidenceManifest
    )
    source_manifest = _load_model(
        store, predecessor_manifest.source_manifest, SourceSnapshotManifest
    )
    if (
        predecessor_manifest.source_snapshot.sha256 != spec.source_snapshot_sha256
        or predecessor_manifest.source_manifest.sha256 != spec.source_manifest_sha256
    ):
        raise U3SuccessorError("predecessor portable source differs from the v2 freeze")
    snapshot = load_source_snapshot(
        source_manifest, store.get_bytes(predecessor_manifest.source_snapshot)
    )
    training_payloads = {
        item.name: store.get_bytes(item.artifact) for item in predecessor_manifest.training_inputs
    }
    exposure_frame = build_training_exposure_frame(training_payloads, spec)
    ledger = build_successor_candidate_ledger(snapshot, spec, exposure_frame)
    items = regenerate_successor_items(snapshot, ledger)
    exposure_audit = audit_training_exposure(snapshot, ledger, exposure_frame)
    boundary_audit = audit_successor_boundaries(snapshot, ledger, spec)
    semantic_audit = audit_semantic_contract(snapshot, boundary_audit, spec)
    shortcut_audit = audit_shortcuts(snapshot, ledger, spec)
    required_event_ids = {row["identity"] for row in snapshot.table_rows("vote_events")}
    xml_by_event = {
        path.stem: path.read_bytes()
        for path in sorted(clerk_cache.glob("us-house-118-*.xml"))
        if path.stem in required_event_ids
    }
    source_probe = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event={},
        sample_seed=spec.authoritative_sample_seed,
        required_sample_size=spec.authoritative_sample_size,
        sample_strata=spec.authoritative_sample_strata,
    )
    source_xml_by_event = {
        event_id: xml_by_event[event_id]
        for event_id in source_probe.required_event_ids
        if event_id in xml_by_event
    }
    source_audit = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event=source_xml_by_event,
        sample_seed=spec.authoritative_sample_seed,
        required_sample_size=spec.authoritative_sample_size,
        sample_strata=spec.authoritative_sample_strata,
    )
    item_audit = audit_authoritative_items(snapshot, ledger, spec, xml_by_event=xml_by_event)
    failures = []
    if not exposure_audit.internally_passed:
        failures.append("training exposure overlap")
    if not boundary_audit.passed:
        failures.append(f"boundary classes {boundary_audit.missing_classes}")
    if not semantic_audit.passed:
        failures.append("semantic zero-shared contract")
    if not shortcut_audit.passed:
        failures.append("shortcut threshold")
    if not source_audit_satisfies_spec(source_audit, spec):
        failures.append("authoritative source audit")
    if not item_audit.passed:
        failures.append("authoritative item census")
    if failures:
        raise U3SuccessorError("U3 successor substantive gates failed: " + "; ".join(failures))
    for event_id, payload in sorted(xml_by_event.items()):
        ref = store.put_bytes(payload, media_type="application/xml")
        if ref.sha256 != sha256_bytes(payload):
            raise U3SuccessorError(f"CAS identity moved for official XML {event_id}")
    predecessor_root_ref = store.put_bytes(predecessor_root_bytes)
    predecessor_bundle_ref = store.put_bytes(
        predecessor_bundle_path.read_bytes(), media_type="application/zip"
    )
    spec_ref = store.put_bytes(spec_bytes)
    manifest = U3SuccessorEvidenceManifest(
        schema_version="phase1-pairwise2-u3-successor-evidence/v2",
        task_id=TASK_ID,
        governing_commit_sha=governing_commit_sha,
        implementation_commit_sha=implementation_commit_sha,
        predecessor_u3_root=predecessor_root_ref,
        predecessor_u3_bundle=predecessor_bundle_ref,
        spec=spec_ref,
        predicate_authority=store.put_bytes(predicate_bytes, media_type="text/markdown"),
        dependency_inventory=_artifact(store, dependency_inventory),
        source_snapshot=predecessor_manifest.source_snapshot,
        source_manifest=predecessor_manifest.source_manifest,
        training_inputs=tuple(
            sorted(predecessor_manifest.training_inputs, key=lambda item: item.name)
        ),
        exposure_frame=_artifact(store, exposure_frame),
        candidate_ledger=_artifact(store, ledger),
        regenerated_items=store.put_bytes(canonical_document_bytes(items)),
        exposure_audit=_artifact(store, exposure_audit),
        semantic_contract_audit=_artifact(store, semantic_audit),
        authoritative_source_audit=_artifact(store, source_audit),
        authoritative_item_audit=_artifact(store, item_audit),
        boundary_audit=_artifact(store, boundary_audit),
        shortcut_audit=_artifact(store, shortcut_audit),
        substantive_u3_passed=True,
        qualification_state="draft",
        blockers=U3_SUCCESSOR_BLOCKERS,
    )
    manifest_ref = _artifact(store, manifest)
    root = U3SuccessorEvidenceRoot(
        schema_version="phase1-pairwise2-u3-successor-root/v2",
        task_id=TASK_ID,
        evidence_manifest=manifest_ref,
        qualification_state="draft",
        blockers=U3_SUCCESSOR_BLOCKERS,
        substantive_u3_passed=True,
    )
    return BuiltU3SuccessorEvidence(
        root=root,
        manifest=manifest,
        manifest_ref=manifest_ref,
        ledger=ledger,
        source_audit=source_audit,
        item_audit=item_audit,
        boundary_audit=boundary_audit,
        shortcut_audit=shortcut_audit,
    )
