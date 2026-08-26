"""Atomic construction and publication of the historical bill case-brief family."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import zipfile
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from lab.eval_v2.bill_case_brief import (
    Citation,
    EvidenceIssue,
    EvidenceRecord,
    EvidenceType,
    FindingState,
    LegislativeCaseBrief,
    ProceduralAssessment,
    ScopeFinding,
    SponsorshipFinding,
    StatusFinding,
    TimelineFinding,
    VoteFinding,
    bind_response_schema_to_system_prompt,
    canonical_json_bytes,
    legislative_case_brief_schema_json,
    records_at_cutoff,
)
from lab.eval_v2.bill_case_brief_gold import (
    INDEPENDENT_REDUCER_VERSION,
    SCORER_VERSION,
    GoldCase,
    RawAction,
    RawAuthorityBill,
    RawSponsorshipEpisode,
    RawVote,
    VerdictValue,
    reconstruct_gold,
    score_case_brief,
)
from lab.eval_v2.bill_case_brief_inventory import (
    Archetype,
    allocate_inventory,
    derive_candidate_features,
    materialize_inventories,
)
from lab.eval_v2.bill_case_brief_source import BuiltSourceBundle
from lab.eval_v2.bill_case_brief_tools import (
    ACTIONS_TOOL,
    CASE_BRIEF_TOOL_NAMES,
    SPONSORSHIP_TOOL,
    VOTES_TOOL,
    CaseToolContext,
    build_case_tools,
    case_tool_registry_attestation,
    validate_raw_tool_results,
)
from lab.eval_v2.successor_case_brief import RESPONSE_MODE, SCIENTIFIC_MANIFEST_SCHEMA
from src.research_runtime.contracts import (
    DecodingConfig,
    ResearchRequest,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TraceEventType,
)
from src.research_runtime.runtime import LangGraphResearchRuntime
from src.research_runtime.tools import effective_tool_registry

FAMILY_ID = "congress-118-historical-bill-case-brief-v1"
FREEZE_SCHEMA_VERSION = "bill-case-brief-freeze-build/v1"
SOURCE_SNAPSHOT_SCHEMA_VERSION = "bill-case-brief-runtime-source/v1"
GOLD_SET_SCHEMA_VERSION = "bill-case-brief-gold-set/v1"
GOLD_AUDIT_SCHEMA_VERSION = "bill-case-brief-gold-audit/v1"
CONSTRUCTION_REFERENCE_SCHEMA_VERSION = "bill-case-brief-construction-reference/v1"
PORTABLE_POOL_MEMBER = "bill_case_brief_construction_pool.json"

DEFAULT_SYSTEM_PROMPT = (
    "You are a cutoff-bound legislative researcher. Use only the three provided "
    "historical evidence tools. Research exactly the bill and inclusive cutoff in the "
    "request. Never use current state, later events, outside knowledge, or unstated "
    "inference as historical fact. Every supported material factual finding must cite "
    "exact observation and record IDs you actually received. Preserve contradictions "
    "and missing evidence as contradictory or unavailable. For an unavailable field, "
    "cite the relevant complete-empty or unavailable observation with an empty record_ids "
    "array. Never cite one record for a different fact. Return one JSON object "
    "matching the frozen LegislativeCaseBrief schema and no surrounding prose."
)

DEFAULT_USER_PROMPT_TEMPLATE = (
    "Prepare the historical legislative case brief for {identifier} ({bill_id}) in "
    "{session_id} through the inclusive cutoff {cutoff}. Call the bound historical "
    "tools before answering. Report only evidence effective on or before that date, "
    "cite exact observed record IDs, and return the frozen JSON response."
)


@dataclass(frozen=True, slots=True)
class FreezeBuild:
    family_id: str
    case_ids: tuple[str, ...]
    payloads: Mapping[str, Mapping[str, Any]]
    portable_pool_bytes: bytes
    allocation_report: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class PublishedFreeze:
    manifest: Mapping[str, Any]
    manifest_reference: Mapping[str, str]
    artifact_references: Mapping[str, Mapping[str, str]]


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, indent=2, sort_keys=True).encode("utf-8") + b"\n"


def _portable_pool_archive(pool: Mapping[str, Any]) -> bytes:
    """Return deterministic ZIP bytes containing the canonical portable pool."""

    from io import BytesIO

    buffer = BytesIO()
    member = zipfile.ZipInfo(PORTABLE_POOL_MEMBER, date_time=(1980, 1, 1, 0, 0, 0))
    member.compress_type = zipfile.ZIP_DEFLATED
    member.create_system = 3
    member.external_attr = 0o100644 << 16
    member.flag_bits = 0
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr(member, canonical_json_bytes(pool) + b"\n")
    return buffer.getvalue()


def _source_digest(case_id: str, records: Sequence[EvidenceRecord]) -> str:
    return _sha256(
        canonical_json_bytes(
            {
                "domain": "legislative-research-tool:bill-case-source/v1",
                "case_id": case_id,
                "records": [record.to_dict() for record in records],
            }
        )
    )


def _raw_authority(
    identity: Mapping[str, Any],
    records: Sequence[EvidenceRecord],
) -> RawAuthorityBill:
    actions = tuple(
        RawAction(
            record_id=row.record_id,
            effective_date=row.effective_date,
            action_order=row.action_order if row.action_order is not None else 0,
            description=str(row.payload["description"]),
            chamber=(str(row.payload["chamber"]) if row.payload.get("chamber") else None),
        )
        for row in sorted(
            (item for item in records if item.record_type is EvidenceType.ACTION),
            key=lambda item: (item.effective_date, item.action_order or 0, item.record_id),
        )
    )
    episode_rows: dict[tuple[str, str, int], list[EvidenceRecord]] = defaultdict(list)
    sponsorship_types = {
        EvidenceType.PRIMARY_SPONSOR,
        EvidenceType.COSPONSOR_ADD,
        EvidenceType.COSPONSOR_RESPONSOR,
        EvidenceType.COSPONSOR_WITHDRAW,
    }
    for row in records:
        if row.record_type in sponsorship_types:
            key = (
                str(row.payload["person_id"]),
                str(row.payload["classification"]),
                int(row.payload["episode"]),
            )
            episode_rows[key].append(row)
    sponsorships: list[RawSponsorshipEpisode] = []
    for (person_id, classification, episode), rows in sorted(episode_rows.items()):
        additions = [
            row
            for row in rows
            if row.record_type
            in {
                EvidenceType.PRIMARY_SPONSOR,
                EvidenceType.COSPONSOR_ADD,
                EvidenceType.COSPONSOR_RESPONSOR,
            }
        ]
        withdrawals = [row for row in rows if row.record_type is EvidenceType.COSPONSOR_WITHDRAW]
        if len(additions) != 1 or len(withdrawals) > 1:
            raise ValueError(
                f"sponsorship episode is not independently reconstructable: {person_id}/{episode}"
            )
        addition = additions[0]
        withdrawal = withdrawals[0] if withdrawals else None
        sponsorships.append(
            RawSponsorshipEpisode(
                person_id=person_id,
                classification=classification,
                episode=episode,
                sponsorship_date=addition.effective_date,
                withdrawal_date=withdrawal.effective_date if withdrawal else None,
                addition_record_id=addition.record_id,
                withdrawal_record_id=withdrawal.record_id if withdrawal else None,
            )
        )

    votes = tuple(
        RawVote(
            record_id=row.record_id,
            event_id=str(row.payload["vote_event_id"]),
            vote_date=row.effective_date,
            chamber=str(row.payload["chamber"]),
            motion=(str(row.payload["question"]) if row.payload.get("question") else None),
            result=(str(row.payload["result"]) if row.payload.get("result") else None),
            yes_count=int(row.payload["tallies"]["yea"]),
            no_count=int(row.payload["tallies"]["nay"]),
            other_count=(
                int(row.payload["tallies"]["present"]) + int(row.payload["tallies"]["not_voting"])
            ),
        )
        for row in sorted(
            (item for item in records if item.record_type is EvidenceType.VOTE),
            key=lambda item: (item.effective_date, str(item.payload["vote_event_id"])),
        )
    )
    return RawAuthorityBill(
        jurisdiction_id=str(identity["jurisdiction_id"]),
        session_id=str(identity["session_id"]),
        bill_id=str(identity["bill_id"]),
        identifier=str(identity["identifier"]),
        introduced_date=date.fromisoformat(str(identity["introduced_date"])),
        actions=actions,
        sponsorships=tuple(sponsorships),
        votes=votes,
    )


def _canonical_witness_brief(
    gold: GoldCase,
    observations: Sequence[Any],
) -> LegislativeCaseBrief:
    by_tool = {observation.tool_name: observation for observation in observations}
    actions = by_tool[ACTIONS_TOOL]
    sponsorship = by_tool[SPONSORSHIP_TOOL]
    votes = by_tool[VOTES_TOOL]
    if not gold.timeline:
        raise ValueError(f"provider-free witness has no action basis: {gold.case_id}")
    scope_citation = (
        Citation(
            observation_id=actions.observation_id,
            record_ids=(gold.timeline[0].record_id,),
        ),
    )
    timeline = tuple(
        TimelineFinding(
            record_id=event.record_id,
            effective_date=event.effective_date,
            description=event.description,
            citations=(
                Citation(
                    observation_id=actions.observation_id,
                    record_ids=(event.record_id,),
                ),
            ),
        )
        for event in gold.timeline
    )
    roll_calls = tuple(
        VoteFinding(
            **vote.model_dump(exclude={"record_id"}),
            record_id=vote.record_id,
            citations=(
                Citation(
                    observation_id=votes.observation_id,
                    record_ids=(vote.record_id,),
                ),
            ),
        )
        for vote in gold.votes
    )
    issues = (
        ()
        if gold.votes
        else (
            EvidenceIssue(
                field="roll_calls",
                state=FindingState.UNAVAILABLE,
                description="No bill-linked roll call was observed through the cutoff.",
                citations=(Citation(observation_id=votes.observation_id, record_ids=()),),
            ),
        )
    )
    brief = LegislativeCaseBrief(
        scope=ScopeFinding(
            jurisdiction_id=gold.jurisdiction_id,
            session_id=gold.session_id,
            bill_id=gold.bill_id,
            identifier=gold.identifier,
            cutoff=gold.cutoff,
            citations=scope_citation,
        ),
        status=StatusFinding(
            state=FindingState.SUPPORTED,
            stage=gold.status,
            citations=(
                Citation(
                    observation_id=actions.observation_id,
                    record_ids=tuple(event.record_id for event in gold.timeline),
                ),
            ),
        ),
        timeline=timeline,
        sponsorship=SponsorshipFinding(
            state=FindingState.SUPPORTED,
            primary_sponsor_id=gold.sponsorship.primary_sponsor_id,
            active_cosponsor_ids=gold.sponsorship.active_cosponsor_ids,
            citations=(
                Citation(
                    observation_id=sponsorship.observation_id,
                    record_ids=gold.sponsorship.record_ids,
                ),
            ),
        ),
        roll_calls=roll_calls,
        evidence_issues=issues,
        assessment=ProceduralAssessment(
            next_step=gold.acceptable_next_steps[0],
            confidence=gold.allowed_confidence[0],
            basis_record_ids=(gold.timeline[-1].record_id,),
            uncertainties=gold.acceptable_uncertainties,
        ),
    )
    return brief


class _ProviderFreeWitnessGraph:
    def __init__(
        self,
        *,
        tools: Sequence[Any],
        context: CaseToolContext,
        gold: GoldCase,
    ) -> None:
        self._tools = tuple(tools)
        self._context = context
        self._gold = gold

    async def ainvoke(
        self, payload: Mapping[str, Any], config: Mapping[str, Any]
    ) -> dict[str, Any]:
        del config
        messages = list(payload.get("messages", ()))
        if len(messages) != 1 or messages[0].get("role") != "user":
            raise ValueError("provider-free witness received the wrong request shape")
        arguments = {
            "bill_id": self._context.bill_id,
            "cutoff": self._context.cutoff.isoformat(),
        }
        tool_calls = [
            {"id": f"witness-{index}", "name": tool.name, "args": arguments}
            for index, tool in enumerate(self._tools, start=1)
        ]
        raw_results = [await tool.ainvoke(arguments) for tool in self._tools]
        observations = validate_raw_tool_results(self._context, raw_results)
        brief = _canonical_witness_brief(self._gold, observations)
        tool_messages = [
            {
                "type": "tool",
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": raw,
            }
            for call, raw in zip(tool_calls, raw_results, strict=True)
        ]
        return {
            "messages": [
                {
                    "type": "ai",
                    "content": "",
                    "tool_calls": tool_calls,
                    "usage_metadata": {"input_tokens": 0, "output_tokens": 0},
                },
                *tool_messages,
                {
                    "type": "ai",
                    "content": brief.model_dump_json(),
                    "usage_metadata": {"input_tokens": 0, "output_tokens": 0},
                },
            ]
        }


async def _run_provider_free_witness(
    context: CaseToolContext,
    gold: GoldCase,
    *,
    system_prompt: str,
    user_prompt: str,
    max_model_calls: int,
    max_total_tokens: int,
    timeout_seconds: float,
) -> dict[str, Any]:
    tools = build_case_tools(context)
    expected_registry = case_tool_registry_attestation(context)
    builder_calls: list[dict[str, Any]] = []

    def builder(**kwargs: Any) -> _ProviderFreeWitnessGraph:
        builder_calls.append(kwargs)
        if kwargs["system_prompt"] != system_prompt:
            raise ValueError("provider-free witness did not receive the frozen system prompt")
        if effective_tool_registry(kwargs["tools"]) != expected_registry:
            raise ValueError("provider-free witness did not receive the frozen tool contract")
        return _ProviderFreeWitnessGraph(tools=kwargs["tools"], context=context, gold=gold)

    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="provider-free-recording-model",
        provider="provider-free",
        model_digest="0" * 64,
        tool_names=CASE_BRIEF_TOOL_NAMES,
        system_prompt=system_prompt,
        decoding=DecodingConfig(temperature=0.0, top_p=1.0, top_k=None, seed=42),
        max_model_calls=max_model_calls,
        max_total_tokens=max_total_tokens,
        timeout_seconds=timeout_seconds,
    )
    runtime = LangGraphResearchRuntime(
        config,
        tools=tools,
        response_format=None,
        model=object(),
        bare_builder=builder,
    )
    result = await runtime.run(
        ResearchRequest(
            prompt=user_prompt,
            thread_id=f"provider-free-witness:{gold.case_id}",
            metadata={"case_id": gold.case_id},
        )
    )
    if result.status is not RunStatus.COMPLETED or result.raw_final_assistant_content is None:
        raise ValueError(f"provider-free runtime witness did not complete: {result.failure}")
    raw_results = [
        event.content for event in result.trace if event.type is TraceEventType.TOOL_RESULT
    ]
    observations = validate_raw_tool_results(context, raw_results)
    brief = LegislativeCaseBrief.model_validate_json(result.raw_final_assistant_content)
    evaluation = score_case_brief(
        brief,
        gold,
        observations,
        expected_source_digest=context.source_digest,
        accounting_available=result.accounting_available,
        model_calls=result.metrics.model_calls,
        max_model_calls=max_model_calls,
        total_tokens=result.metrics.total_tokens,
        max_total_tokens=max_total_tokens,
    )
    verdicts = {
        name: getattr(evaluation, name).verdict.value
        for name in ("factual", "evidence", "judgment", "harness", "resources")
    }
    if set(verdicts.values()) != {VerdictValue.PASS.value}:
        raise ValueError(f"provider-free witness failed for {gold.case_id}: {verdicts}")
    return {
        "case_id": gold.case_id,
        "observation_ids": [observation.observation_id for observation in observations],
        "prompt_sha256": _sha256(user_prompt.encode("utf-8")),
        "system_prompt_sha256": _sha256(system_prompt.encode("utf-8")),
        "tool_registry_sha256": _sha256(canonical_json_bytes(expected_registry)),
        "trace_event_types": [event.type.value for event in result.trace],
        "runtime_fingerprint": config.fingerprint,
        "builder_call_count": len(builder_calls),
        "verdicts": verdicts,
        "valid": True,
    }


def _provider_free_witness(
    context: CaseToolContext,
    gold: GoldCase,
    *,
    system_prompt: str,
    user_prompt: str,
    max_model_calls: int,
    max_total_tokens: int,
    timeout_seconds: float,
) -> dict[str, Any]:
    return asyncio.run(
        _run_provider_free_witness(
            context,
            gold,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_model_calls=max_model_calls,
            max_total_tokens=max_total_tokens,
            timeout_seconds=timeout_seconds,
        )
    )


def build_freeze(
    bundle: BuiltSourceBundle,
    *,
    source_input: Mapping[str, Any] | None = None,
    candidate_enumeration: Sequence[Mapping[str, Any]] | None = None,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    user_prompt_template: str = DEFAULT_USER_PROMPT_TEMPLATE,
    max_model_calls: int = 6,
    max_total_tokens: int = 32768,
    timeout_seconds: float = 900.0,
) -> FreezeBuild:
    """Construct and independently audit all pre-manifest family payloads."""

    response_schema_json = legislative_case_brief_schema_json()
    visible_system_prompt = bind_response_schema_to_system_prompt(system_prompt)
    feature_pool = dict(bundle.construction_pool)
    if candidate_enumeration is not None:
        feature_pool["candidates"] = list(candidate_enumeration)
    features = derive_candidate_features(feature_pool)
    rosters, allocation_report = allocate_inventory(features)
    operator_inventory, runtime_inventory = materialize_inventories(
        rosters,
        construction_pool_sha256=str(bundle.construction_pool["construction_pool_sha256"]),
    )
    pool_by_bill = {
        str(candidate["identity"]["bill_id"]): candidate
        for candidate in bundle.construction_pool["candidates"]
    }
    roster_by_bill = {row.selected.bill_id: row for row in rosters}

    source_cases: list[dict[str, Any]] = []
    gold_cases: list[dict[str, Any]] = []
    audit_cases: list[dict[str, Any]] = []
    witness_cases: list[dict[str, Any]] = []
    first_context: CaseToolContext | None = None
    for case in runtime_inventory["cases"]:
        case_id = str(case["case_id"])
        bill_id = str(case["bill_id"])
        cutoff = date.fromisoformat(str(case["cutoff"]))
        candidate = pool_by_bill[bill_id]
        all_records = tuple(EvidenceRecord.from_dict(record) for record in candidate["records"])
        scoped_records = records_at_cutoff(all_records, bill_id=bill_id, cutoff=cutoff)
        source_digest = _source_digest(case_id, scoped_records)
        source_case = {
            "case_id": case_id,
            "source_digest": source_digest,
            "records": [record.to_dict() for record in scoped_records],
        }
        source_cases.append(source_case)
        context = CaseToolContext(
            case_id=case_id,
            bill_id=bill_id,
            cutoff=cutoff,
            source_digest=source_digest,
            records=scoped_records,
        )
        first_context = first_context or context

        raw = _raw_authority(candidate["identity"], all_records)
        try:
            gold = reconstruct_gold(raw, case_id=case_id, cutoff=cutoff)
        except ValueError as exc:
            raise ValueError(f"independent gold reconstruction failed for {case_id}") from exc
        roster = roster_by_bill[bill_id]
        qualification = roster.selected.qualification(roster.archetype)
        if qualification is None:
            raise ValueError(f"selected case lacks its assigned archetype: {case_id}")
        record_ids = {record.record_id for record in scoped_records}
        gold_record_ids = {
            *(event.record_id for event in gold.timeline),
            *gold.sponsorship.record_ids,
            *(vote.record_id for vote in gold.votes),
        }
        reasons: list[str] = []
        if gold.status != qualification.historical_stage:
            reasons.append("independent status differs from allocation qualification")
        if not gold_record_ids <= record_ids:
            reasons.append("independent gold cites records outside cutoff source")
        if str(case["primary_archetype"]) != roster.archetype.value:
            reasons.append("runtime archetype differs from allocation")
        audit_cases.append(
            {
                "case_id": case_id,
                "bill_id": bill_id,
                "cutoff": cutoff.isoformat(),
                "primary_archetype": roster.archetype.value,
                "source_digest": source_digest,
                "gold_sha256": gold.gold_sha256,
                "valid": not reasons,
                "reasons": reasons,
            }
        )
        gold_cases.append({"case_id": case_id, "gold_case": gold.model_dump(mode="json")})
        try:
            user_prompt = user_prompt_template.format_map(
                {key: str(value) for key, value in case.items()}
            )
        except (KeyError, ValueError) as exc:
            raise ValueError(f"cannot render frozen prompt for {case_id}") from exc
        witness_cases.append(
            _provider_free_witness(
                context,
                gold,
                system_prompt=visible_system_prompt,
                user_prompt=user_prompt,
                max_model_calls=max_model_calls,
                max_total_tokens=max_total_tokens,
                timeout_seconds=timeout_seconds,
            )
        )

    if first_context is None or len(source_cases) != 48:
        raise ValueError("freeze construction did not produce exactly 48 cases")
    census = allocation_report["census"]
    if any(int(census[archetype.value]) < 24 for archetype in Archetype):
        raise ValueError("freeze census no longer satisfies the 24-case minimum")
    invalid = [row for row in audit_cases if not row["valid"]]
    if invalid:
        raise ValueError(f"independent gold audit failed: {invalid[:3]}")

    portable_pool = _portable_pool_archive(bundle.construction_pool)
    source_manifest_bytes = _json_bytes(bundle.source_manifest)
    construction_ref = {
        "schema_version": CONSTRUCTION_REFERENCE_SCHEMA_VERSION,
        "construction_pool_sha256": bundle.construction_pool["construction_pool_sha256"],
        "portable_archive_member": PORTABLE_POOL_MEMBER,
        "portable_archive_sha256": _sha256(portable_pool),
        "source_manifest_sha256": _sha256(source_manifest_bytes),
        "allocation_report": allocation_report,
    }
    if source_input is not None:
        construction_ref["source_input_sha256"] = _sha256(_json_bytes(source_input))
    source_snapshot = {
        "schema_version": SOURCE_SNAPSHOT_SCHEMA_VERSION,
        "inclusive_cutoff": True,
        "cases": source_cases,
    }
    gold_set = {
        "schema_version": GOLD_SET_SCHEMA_VERSION,
        "independent_reducer_version": INDEPENDENT_REDUCER_VERSION,
        "cases": gold_cases,
    }
    gold_audit = {
        "schema_version": GOLD_AUDIT_SCHEMA_VERSION,
        "valid": True,
        "case_count": len(audit_cases),
        "cases": audit_cases,
    }
    payloads: dict[str, Mapping[str, Any]] = {
        "construction_pool": construction_ref,
        "source_manifest": bundle.source_manifest,
        "operator_allocation": operator_inventory,
        "runtime_inventory": runtime_inventory,
        "source_snapshot": source_snapshot,
        "gold": gold_set,
        "gold_audit": gold_audit,
        "provider_witness_audit": {
            "schema_version": "bill-case-brief-provider-witness-audit/v1",
            "provider_invoked": False,
            "exposure_claimed": False,
            "case_count": len(witness_cases),
            "valid": all(row["valid"] for row in witness_cases),
            "cases": witness_cases,
        },
        "response_schema": {
            "schema_version": "bill-case-brief-response-contract/v1",
            "json_schema": LegislativeCaseBrief.model_json_schema(),
        },
        "tool_contract": {
            "schema_version": "bill-case-brief-tool-contract/v1",
            "tool_names": list(CASE_BRIEF_TOOL_NAMES),
            "effective_registry": case_tool_registry_attestation(first_context),
            "server_bound_scope": True,
            "inclusive_cutoff": True,
        },
        "prompt_contract": {
            "schema_version": "bill-case-brief-prompt-contract/v2",
            "base_system_prompt": system_prompt,
            "system_prompt": visible_system_prompt,
            "response_schema_sha256": _sha256(response_schema_json.encode("utf-8")),
            "user_prompt_template": user_prompt_template,
        },
        "runtime_profile": {
            "schema_version": "bill-case-brief-runtime-profile/v1",
            "arm": RuntimeArm.BARE.value,
            "tool_names": list(CASE_BRIEF_TOOL_NAMES),
            "response_mode": RESPONSE_MODE,
            "conversation_scope": "fresh-per-case",
        },
        "scorer_contract": {
            "schema_version": "bill-case-brief-scorer-contract/v1",
            "scorer_version": SCORER_VERSION,
            "dimensions": ["factual", "evidence", "judgment", "harness", "resources"],
            "cross_dimension_rescue": False,
        },
        "resource_budget": {
            "schema_version": "bill-case-brief-resource-budget/v1",
            "max_model_calls": max_model_calls,
            "max_total_tokens": max_total_tokens,
            "timeout_seconds": timeout_seconds,
        },
    }
    if source_input is not None:
        payloads["source_input"] = dict(source_input)
    return FreezeBuild(
        family_id=FAMILY_ID,
        case_ids=tuple(str(case["case_id"]) for case in runtime_inventory["cases"]),
        payloads=payloads,
        portable_pool_bytes=portable_pool,
        allocation_report=allocation_report,
    )


def _write_exclusive(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        raise ValueError(f"immutable freeze member already exists: {path}") from exc
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


def _write_or_verify(path: Path, raw: bytes) -> None:
    if path.exists():
        try:
            existing = path.read_bytes()
        except OSError as exc:
            raise ValueError(f"cannot read immutable freeze member: {path}") from exc
        if existing != raw:
            raise ValueError(f"immutable freeze member differs: {path}")
        return
    _write_exclusive(path, raw)


def stage_freeze(build: FreezeBuild, staging_dir: Path) -> Mapping[str, Path]:
    """Write and re-read a complete noncanonical family staging directory."""

    if staging_dir.exists():
        raise ValueError("freeze staging directory already exists")
    staging_dir.mkdir(parents=True)
    paths: dict[str, Path] = {}
    for role, payload in sorted(build.payloads.items()):
        path = staging_dir / f"{role}.json"
        _write_exclusive(path, _json_bytes(payload))
        if json.loads(path.read_bytes()) != payload:
            raise ValueError(f"staged artifact failed round-trip: {role}")
        paths[role] = path
    pool_path = staging_dir / "construction_pool.json.zip"
    _write_exclusive(pool_path, build.portable_pool_bytes)
    with zipfile.ZipFile(pool_path) as archive:
        if archive.namelist() != [PORTABLE_POOL_MEMBER]:
            raise ValueError("portable construction pool has the wrong member set")
        pool = json.loads(archive.read(PORTABLE_POOL_MEMBER))
    if pool.get("construction_pool_sha256") != build.payloads["construction_pool"].get(
        "construction_pool_sha256"
    ):
        raise ValueError("portable construction pool digest differs from its reference")
    paths["portable_construction_pool"] = pool_path
    return paths


def publish_staged_freeze(
    build: FreezeBuild,
    *,
    staging_dir: Path,
    repo_root: Path,
    artifact_dir: Path,
    manifest_path: Path,
    role_paths: Mapping[str, Path] | None = None,
    fail_after_role: Callable[[str], None] | None = None,
) -> PublishedFreeze:
    """Publish immutable members and write the admitting scientific manifest last."""

    root = repo_root.resolve()
    artifact_root = artifact_dir.resolve()
    manifest_target = manifest_path.resolve()
    if not artifact_root.is_relative_to(root) or not manifest_target.is_relative_to(root):
        raise ValueError("freeze publication paths must remain inside the repository")

    staged = {path.stem.removesuffix(".json"): path for path in staging_dir.glob("*.json")}
    staged["portable_construction_pool"] = staging_dir / "construction_pool.json.zip"
    expected = set(build.payloads) | {"portable_construction_pool"}
    if set(staged) != expected:
        raise ValueError("staging directory is incomplete or contains unknown members")

    members: dict[str, tuple[Path, bytes]] = {}
    references: dict[str, dict[str, str]] = {}
    for role in sorted(staged):
        suffix = ".json.zip" if role == "portable_construction_pool" else ".json"
        target = (
            role_paths[role].resolve()
            if role_paths is not None and role in role_paths
            else artifact_root / f"{role}{suffix}"
        )
        if not target.is_relative_to(root):
            raise ValueError(f"freeze role path escapes repository: {role}")
        raw = staged[role].read_bytes()
        members[role] = (target, raw)
        references[role] = {
            "path": target.relative_to(root).as_posix(),
            "sha256": _sha256(raw),
        }

    construction = dict(build.payloads["construction_pool"])
    if (
        references["portable_construction_pool"]["sha256"]
        != construction["portable_archive_sha256"]
    ):
        raise ValueError("published portable pool differs from construction reference")
    if references["source_manifest"]["sha256"] != construction["source_manifest_sha256"]:
        raise ValueError("published source manifest differs from construction reference")
    if (
        "source_input_sha256" in construction
        and references.get("source_input", {}).get("sha256") != construction["source_input_sha256"]
    ):
        raise ValueError("published source input differs from construction reference")

    manifest_artifacts = {
        role: reference
        for role, reference in references.items()
        if role != "portable_construction_pool"
    }
    manifest = {
        "schema_version": SCIENTIFIC_MANIFEST_SCHEMA,
        "freeze_schema_version": FREEZE_SCHEMA_VERSION,
        "family_id": build.family_id,
        "case_ids": list(build.case_ids),
        "artifacts": manifest_artifacts,
        "portable_construction_pool": references["portable_construction_pool"],
        "allocation_report_sha256": build.allocation_report["report_sha256"],
        "publication_rule": "scientific-manifest-written-last",
    }
    manifest_raw = _json_bytes(manifest)
    if manifest_target.exists() and manifest_target.read_bytes() != manifest_raw:
        raise ValueError("existing scientific manifest differs from this freeze")
    for role in sorted(members):
        target, raw = members[role]
        _write_or_verify(target, raw)
        if fail_after_role is not None:
            fail_after_role(role)
    _write_or_verify(manifest_target, manifest_raw)
    manifest_reference = {
        "path": manifest_target.relative_to(root).as_posix(),
        "sha256": _sha256(manifest_raw),
    }
    return PublishedFreeze(
        manifest=manifest,
        manifest_reference=manifest_reference,
        artifact_references=references,
    )


def build_run_spec(
    published: PublishedFreeze,
    *,
    exposure_ledger: Mapping[str, Any],
    repo_root: Path,
    run_id: str = "bill-case-brief-qwen35-v1",
    outcome_root: str = "lab/eval_v2/runs/bill-case-brief-qwen35-v1/outcomes",
) -> Mapping[str, Any]:
    """Create the provider-neutral, fully pinned admission spec for the later Qwen run."""

    inventory_ref = published.artifact_references["runtime_inventory"]
    inventory = json.loads((repo_root / inventory_ref["path"]).read_bytes())
    prompt = json.loads(
        (repo_root / published.artifact_references["prompt_contract"]["path"]).read_bytes()
    )
    budget = json.loads(
        (repo_root / published.artifact_references["resource_budget"]["path"]).read_bytes()
    )
    decoding = DecodingConfig(temperature=0.0, top_p=1.0, top_k=None, seed=42)
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="legislative-qwen3.5:27b-q3-text-16k",
        provider="local_openai_compatible",
        endpoint="http://127.0.0.1:11434/v1",
        model_digest="550876f30d77dca2f215ef5a3c30e0f71fff63f5e8afadca4805c0b483b9b21e",
        tool_names=CASE_BRIEF_TOOL_NAMES,
        system_prompt=str(prompt["system_prompt"]),
        decoding=decoding,
        max_model_calls=int(budget["max_model_calls"]),
        max_total_tokens=int(budget["max_total_tokens"]),
        timeout_seconds=float(budget["timeout_seconds"]),
    )
    return {
        "schema_version": "bill-case-brief-run-spec/v1",
        "claim_adapter": "bill-case-brief/v1",
        "run_id": run_id,
        "expected_case_count": len(inventory["cases"]),
        "outcome_root": outcome_root,
        "scientific_manifest": dict(published.manifest_reference),
        "scientific_manifest_sha256": published.manifest_reference["sha256"],
        "exposure_ledger": dict(exposure_ledger),
        "runtime": {
            "arm": config.arm.value,
            "model": config.model,
            "provider": config.provider,
            "endpoint": config.endpoint,
            "model_digest": config.model_digest,
            "tool_names": list(config.tool_names),
            "decoding": decoding.model_dump(mode="json"),
            "max_model_calls": config.max_model_calls,
            "max_total_tokens": int(budget["max_total_tokens"]),
            "timeout_seconds": config.timeout_seconds,
            "fingerprint": config.fingerprint,
        },
        "cases": inventory["cases"],
    }


def remove_staging_directory(staging_dir: Path) -> None:
    """Remove only a resolved noncanonical staging directory after publication."""

    resolved = staging_dir.resolve()
    if not staging_dir.name.startswith(".bill-case-brief-staging-"):
        raise ValueError("refusing to remove a nonstandard staging directory")
    if resolved.exists():
        shutil.rmtree(resolved)


__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "DEFAULT_USER_PROMPT_TEMPLATE",
    "FAMILY_ID",
    "FreezeBuild",
    "PublishedFreeze",
    "build_freeze",
    "build_run_spec",
    "publish_staged_freeze",
    "stage_freeze",
]
