from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from lab.eval_v2.bill_case_brief import (
    Citation,
    EvidenceRecord,
    EvidenceType,
    FindingState,
    HistoricalStage,
    LegislativeCaseBrief,
    ProceduralAssessment,
    ScopeFinding,
    SourceBinding,
    SponsorshipFinding,
    StatusFinding,
    TimelineFinding,
    bind_response_schema_to_system_prompt,
    legislative_case_brief_schema_json,
)
from lab.eval_v2.bill_case_brief_gold import (
    SCORER_VERSION,
    RawAction,
    RawAuthorityBill,
    RawSponsorshipEpisode,
    reconstruct_gold,
)
from lab.eval_v2.bill_case_brief_tools import (
    ACTIONS_TOOL,
    CASE_BRIEF_TOOL_NAMES,
    SPONSORSHIP_TOOL,
    CaseToolContext,
    case_tool_registry_attestation,
    execute_case_tool,
)
from lab.eval_v2.exposure_ledger import (
    audit_exposure_cohort,
    claim_exposure_candidate,
    create_exposure_genesis,
    register_exposure_genesis,
)
from lab.eval_v2.successor_case_brief import (
    RESPONSE_MODE,
    PreparedRun,
    _append_resumption,
    _assert_provider_execution_matches,
    _context_capacity_attestation,
    _provider_execution_attestation,
    execute_run,
    main,
    preflight_run_spec,
    reconcile_run,
    write_outcome,
)
from src.research_runtime.contracts import (
    ApparatusFailure,
    CompletionProvenance,
    DecodingConfig,
    FailureKind,
    ResearchRequest,
    ResearchRunResult,
    RunMetrics,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TerminalPhase,
    TraceEvent,
    TraceEventType,
)


def _write_json(root: Path, relative: str, payload: object) -> dict[str, str]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode()
    path.write_bytes(raw)
    return {"path": relative, "sha256": hashlib.sha256(raw).hexdigest()}


def _case_material(
    case_id: str,
    number: int,
    *,
    action_description: str = "Introduced in House",
) -> tuple[dict[str, Any], dict[str, Any]]:
    bill_id = f"us:118:hr{number}"
    cutoff = date(2023, 1, number + 2)
    source = SourceBinding(
        authority="synthetic-official",
        archive_sha256="a" * 64,
        member_path=f"bill-{number}.xml",
        member_sha256="b" * 64,
        locator="bill",
    )
    action = EvidenceRecord.create(
        record_type=EvidenceType.ACTION,
        bill_id=bill_id,
        effective_date=cutoff,
        action_order=0,
        payload={"description": action_description},
        source=source,
    )
    sponsor = EvidenceRecord.create(
        record_type=EvidenceType.PRIMARY_SPONSOR,
        bill_id=bill_id,
        effective_date=cutoff,
        payload={
            "person_id": f"P{number}",
            "classification": "primary",
            "episode": 0,
            "is_original_cosponsor": None,
        },
        source=source,
    )
    raw = RawAuthorityBill(
        jurisdiction_id="us",
        session_id="us-118",
        bill_id=bill_id,
        identifier=f"HR {number}",
        introduced_date=cutoff,
        actions=(
            RawAction(
                record_id=action.record_id,
                effective_date=cutoff,
                action_order=0,
                description=action_description,
            ),
        ),
        sponsorships=(
            RawSponsorshipEpisode(
                person_id=f"P{number}",
                classification="primary",
                episode=0,
                sponsorship_date=cutoff,
                withdrawal_date=None,
                addition_record_id=sponsor.record_id,
                withdrawal_record_id=None,
            ),
        ),
        votes=(),
    )
    gold = reconstruct_gold(raw, case_id=case_id, cutoff=cutoff)
    case = {
        "position": number,
        "case_id": case_id,
        "bill_id": bill_id,
        "jurisdiction_id": "us",
        "session_id": "us-118",
        "identifier": f"HR {number}",
        "cutoff": cutoff.isoformat(),
        "prompt": f"Research {bill_id} through {cutoff.isoformat()} and return JSON.",
    }
    source_case = {
        "case_id": case_id,
        "source_digest": hashlib.sha256(case_id.encode()).hexdigest(),
        "records": [action.to_dict(), sponsor.to_dict()],
    }
    return case, {"source": source_case, "gold": gold.model_dump(mode="json")}


def _build_family(
    tmp_path: Path,
    count: int = 2,
    *,
    model: str = "synthetic-model",
    context_window_tokens: int | None = None,
    oversized_case: int | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    cases = []
    material = []
    for number in range(1, count + 1):
        case, case_material = _case_material(
            f"case-{number}",
            number,
            action_description=(
                "Introduced in House " + "synthetic oversized evidence " * 4000
                if number == oversized_case
                else "Introduced in House"
            ),
        )
        cases.append(case)
        material.append(case_material)
    context = CaseToolContext(
        case_id=cases[0]["case_id"],
        bill_id=cases[0]["bill_id"],
        cutoff=date.fromisoformat(cases[0]["cutoff"]),
        source_digest=material[0]["source"]["source_digest"],
        records=tuple(EvidenceRecord.from_dict(item) for item in material[0]["source"]["records"]),
    )
    base_system_prompt = "Use only the three historical evidence tools."
    system_prompt = bind_response_schema_to_system_prompt(base_system_prompt)
    response_schema_sha256 = hashlib.sha256(
        legislative_case_brief_schema_json().encode()
    ).hexdigest()
    artifacts = {
        "construction_pool": _write_json(
            tmp_path, "freeze/construction.json", {"schema_version": "construction/v1"}
        ),
        "runtime_inventory": _write_json(
            tmp_path,
            "freeze/inventory.json",
            {"schema_version": "bill-case-brief-runtime-inventory/v1", "cases": cases},
        ),
        "source_snapshot": _write_json(
            tmp_path,
            "freeze/source.json",
            {
                "schema_version": "bill-case-brief-runtime-source/v1",
                "cases": [item["source"] for item in material],
            },
        ),
        "gold": _write_json(
            tmp_path,
            "freeze/gold.json",
            {
                "schema_version": "bill-case-brief-gold-set/v1",
                "cases": [item["gold"] for item in material],
            },
        ),
        "gold_audit": _write_json(
            tmp_path, "freeze/gold-audit.json", {"valid": True, "case_count": count}
        ),
        "response_schema": _write_json(
            tmp_path,
            "freeze/response-schema.json",
            {"json_schema": LegislativeCaseBrief.model_json_schema()},
        ),
        "tool_contract": _write_json(
            tmp_path,
            "freeze/tools.json",
            {"effective_registry": case_tool_registry_attestation(context)},
        ),
        "prompt_contract": _write_json(
            tmp_path,
            "freeze/prompt.json",
            {
                "schema_version": "bill-case-brief-prompt-contract/v2",
                "base_system_prompt": base_system_prompt,
                "system_prompt": system_prompt,
                "response_schema_sha256": response_schema_sha256,
            },
        ),
        "runtime_profile": _write_json(
            tmp_path,
            "freeze/profile.json",
            {
                "arm": "bare",
                "tool_names": list(CASE_BRIEF_TOOL_NAMES),
                "response_mode": RESPONSE_MODE,
            },
        ),
        "scorer_contract": _write_json(
            tmp_path, "freeze/scorer.json", {"scorer_version": SCORER_VERSION}
        ),
        "resource_budget": _write_json(
            tmp_path,
            "freeze/budget.json",
            {"max_model_calls": 4, "max_total_tokens": 4096, "timeout_seconds": 30.0},
        ),
    }
    manifest_ref = _write_json(
        tmp_path,
        "freeze/manifest.json",
        {
            "schema_version": "bill-case-brief-scientific-manifest/v1",
            "case_ids": [case["case_id"] for case in cases],
            "artifacts": artifacts,
        },
    )
    genesis_path = tmp_path / "lab/eval_v2/fixtures/synthetic-case-brief-ledger.json"
    genesis_path.parent.mkdir(parents=True, exist_ok=True)
    exposure = create_exposure_genesis(
        family_id="synthetic-case-brief-family",
        candidate_ids=[case["case_id"] for case in cases],
        scientific_manifest_sha256=manifest_ref["sha256"],
        output_path=genesis_path,
        repo_root=tmp_path,
    )
    register_exposure_genesis(exposure, repo_root=tmp_path)
    decoding = DecodingConfig(temperature=0.0, top_p=1.0, top_k=20, seed=7)
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model=model,
        provider="synthetic",
        model_digest="c" * 64,
        tool_names=CASE_BRIEF_TOOL_NAMES,
        system_prompt=system_prompt,
        decoding=decoding,
        max_model_calls=4,
        max_total_tokens=4096,
        context_window_tokens=context_window_tokens,
        timeout_seconds=30.0,
    )
    spec = {
        "schema_version": "bill-case-brief-run-spec/v1",
        "claim_adapter": "bill-case-brief/v1",
        "run_id": "synthetic-case-brief-run",
        "expected_case_count": count,
        "outcome_root": "lab/eval_v2/runs/synthetic-case-brief-run/outcomes",
        "scientific_manifest": manifest_ref,
        "scientific_manifest_sha256": manifest_ref["sha256"],
        "exposure_ledger": exposure,
        "runtime": {
            "arm": "bare",
            "model": model,
            "provider": "synthetic",
            "model_digest": "c" * 64,
            "tool_names": list(CASE_BRIEF_TOOL_NAMES),
            "decoding": decoding.model_dump(mode="json"),
            "max_model_calls": 4,
            "max_total_tokens": 4096,
            **(
                {"context_window_tokens": context_window_tokens}
                if context_window_tokens is not None
                else {}
            ),
            "timeout_seconds": 30.0,
            "fingerprint": config.fingerprint,
        },
        "cases": cases,
    }
    spec_path = tmp_path / "lab/eval_v2/specs/synthetic-case-brief.json"
    _write_json(
        tmp_path,
        spec_path.relative_to(tmp_path).as_posix(),
        spec,
    )
    return spec_path, cases


def _brief(case: Any) -> str:
    observations = {
        name: execute_case_tool(
            case.context,
            name,
            {"bill_id": case.context.bill_id, "cutoff": case.context.cutoff.isoformat()},
        )
        for name in CASE_BRIEF_TOOL_NAMES
    }
    action = EvidenceRecord.from_dict(observations[ACTIONS_TOOL].records[0])
    sponsor = EvidenceRecord.from_dict(observations[SPONSORSHIP_TOOL].records[0])
    action_citation = Citation(
        observation_id=observations[ACTIONS_TOOL].observation_id,
        record_ids=(action.record_id,),
    )
    sponsor_citation = Citation(
        observation_id=observations[SPONSORSHIP_TOOL].observation_id,
        record_ids=(sponsor.record_id,),
    )
    brief = LegislativeCaseBrief(
        scope=ScopeFinding(
            jurisdiction_id=case.gold.jurisdiction_id,
            session_id=case.gold.session_id,
            bill_id=case.gold.bill_id,
            identifier=case.gold.identifier,
            cutoff=case.gold.cutoff,
            citations=(action_citation,),
        ),
        status=StatusFinding(
            state=FindingState.SUPPORTED,
            stage=HistoricalStage.INTRODUCED,
            citations=(action_citation,),
        ),
        timeline=(
            TimelineFinding(
                record_id=action.record_id,
                effective_date=action.effective_date,
                description=str(action.payload["description"]),
                citations=(action_citation,),
            ),
        ),
        sponsorship=SponsorshipFinding(
            state=FindingState.SUPPORTED,
            primary_sponsor_id=str(sponsor.payload["person_id"]),
            active_cosponsor_ids=(),
            citations=(sponsor_citation,),
        ),
        roll_calls=(),
        evidence_issues=(),
        assessment=ProceduralAssessment(
            next_step="committee consideration or further referral",
            confidence="low",
            basis_record_ids=(action.record_id,),
            uncertainties=("no linked roll call observed",),
        ),
    )
    return brief.model_dump_json()


def _result(case: Any, *, raw: str | None, leak: bool = False) -> ResearchRunResult:
    trace = []
    for sequence, name in enumerate(CASE_BRIEF_TOOL_NAMES):
        observation = execute_case_tool(
            case.context,
            name,
            {"bill_id": case.context.bill_id, "cutoff": case.context.cutoff.isoformat()},
        ).model_dump(mode="json")
        if leak and name == ACTIONS_TOOL:
            leaked = EvidenceRecord.create(
                record_type=EvidenceType.ACTION,
                bill_id=case.context.bill_id,
                effective_date=case.context.cutoff.replace(year=case.context.cutoff.year + 1),
                action_order=99,
                payload={"description": "Became law"},
                source=case.context.records[0].source,
            )
            observation["records"].append(leaked.to_dict())
        trace.append(
            TraceEvent(
                sequence=sequence,
                type=TraceEventType.TOOL_RESULT,
                name=name,
                content=observation,
            )
        )
    return ResearchRunResult(
        status=RunStatus.COMPLETED,
        config=case.runtime_config,
        request=case.request,
        final_text=raw,
        raw_final_assistant_content=raw,
        completion_provenance=(
            CompletionProvenance.ASSISTANT_MESSAGE if raw is not None else CompletionProvenance.NONE
        ),
        trace=tuple(trace),
        metrics=RunMetrics(model_calls=1, input_tokens=10, output_tokens=10, total_tokens=20),
        invocation_started=True,
        terminal_phase=TerminalPhase.COMPLETED,
        accounting_available=True,
    )


class _Runtime:
    def __init__(self, result_factory: Any, **kwargs: Any):
        self.config = kwargs["config"]
        self.context = kwargs["context"]
        self.case = kwargs["case"]
        self.result_factory = result_factory

    async def run(self, request: Any) -> ResearchRunResult:
        carrier = type(
            "Carrier",
            (),
            {
                "context": self.context,
                "gold": self.case.gold,
                "runtime_config": self.config,
                "request": request,
            },
        )
        return self.result_factory(carrier)


def test_provider_free_preflight_is_a_sealed_canonical_witness(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec_path, cases = _build_family(tmp_path)
    before = (tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json").read_bytes()

    prepared = preflight_run_spec(spec_path, repo_root=tmp_path)
    assert tuple(case.case_id for case in prepared.cases) == tuple(
        case["case_id"] for case in cases
    )
    assert (
        main(
            [
                "preflight",
                "--spec",
                str(spec_path),
                "--repo-root",
                str(tmp_path),
                "--no-provider",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["provider_invoked"] is False
    assert report["still_sealed"] == [case["case_id"] for case in cases]
    assert (tmp_path / "lab/eval_v2/fixtures/heldout_exposure_heads_v1.json").read_bytes() == before


def test_provider_free_preflight_rejects_context_overflow_before_claim(tmp_path: Path) -> None:
    spec_path, cases = _build_family(
        tmp_path,
        model="synthetic-model-16k",
        context_window_tokens=16384,
        oversized_case=2,
    )

    with pytest.raises(ValueError, match="context capacity preflight rejected case-2"):
        preflight_run_spec(spec_path, repo_root=tmp_path)

    spec = json.loads(spec_path.read_bytes())
    audit = audit_exposure_cohort(
        spec["exposure_ledger"],
        [case["case_id"] for case in cases],
        repo_root=tmp_path,
        require_current_head=True,
    )
    assert audit["write_ahead_claim_count"] == 0


def test_live_run_cli_requires_explicit_confirmation_and_executes_pinned_spec(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec_path = tmp_path / "run-spec.json"
    spec_path.write_text("{}", encoding="utf-8")
    calls: list[tuple[Path, Path, bool]] = []

    async def fake_execute(
        path: Path,
        *,
        repo_root: Path,
        resume_after_apparatus: bool,
    ) -> dict[str, Any]:
        calls.append((path, repo_root, resume_after_apparatus))
        return {"stopped": False, "submitted": ["case-1"]}

    monkeypatch.setattr("lab.eval_v2.successor_case_brief.execute_run", fake_execute)

    with pytest.raises(SystemExit, match="--confirm-live-provider"):
        main(["run", "--spec", str(spec_path), "--repo-root", str(tmp_path)])

    assert (
        main(
            [
                "run",
                "--spec",
                str(spec_path),
                "--repo-root",
                str(tmp_path),
                "--confirm-live-provider",
            ]
        )
        == 0
    )
    assert calls == [(spec_path, tmp_path.resolve(), False)]
    assert json.loads(capsys.readouterr().out) == {
        "stopped": False,
        "submitted": ["case-1"],
    }


def test_preflight_rejects_a_tampered_scientific_artifact_before_claim(tmp_path: Path) -> None:
    spec_path, cases = _build_family(tmp_path, count=1)
    source_path = tmp_path / "freeze/source.json"
    source_path.write_bytes(source_path.read_bytes() + b"\n")

    with pytest.raises(ValueError, match="scientific artifact source_snapshot digest mismatch"):
        preflight_run_spec(spec_path, repo_root=tmp_path)

    spec = json.loads(spec_path.read_bytes())
    audit = audit_exposure_cohort(
        spec["exposure_ledger"],
        [cases[0]["case_id"]],
        repo_root=tmp_path,
        require_current_head=True,
    )
    assert audit["valid"] is True
    assert audit["write_ahead_claim_count"] == 0


def test_resume_rejects_a_claim_bound_to_another_run_and_spec(tmp_path: Path) -> None:
    spec_path, cases = _build_family(tmp_path, count=1)
    prepared = preflight_run_spec(spec_path, repo_root=tmp_path)
    foreign_spec = json.loads(spec_path.read_bytes())
    foreign_spec["run_id"] = "foreign-case-brief-run"
    foreign_reference = _write_json(
        tmp_path,
        "lab/eval_v2/specs/foreign-case-brief.json",
        foreign_spec,
    )
    claim_exposure_candidate(
        prepared.spec["exposure_ledger"],
        cases[0]["case_id"],
        spec_snapshot=foreign_reference,
        run_id="foreign-case-brief-run",
        repo_root=tmp_path,
    )

    with pytest.raises(ValueError, match="another run or spec snapshot"):
        reconcile_run(prepared)


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_completion", ["not-json", ""])
async def test_malformed_model_output_continues_and_uses_fresh_state(
    tmp_path: Path, raw_completion: str
) -> None:
    spec_path, cases = _build_family(tmp_path)
    contexts = []
    threads = []

    def factory(**kwargs: Any) -> _Runtime:
        contexts.append(id(kwargs["context"]))

        class CapturingRuntime(_Runtime):
            async def run(self, request: Any) -> ResearchRunResult:
                threads.append(request.thread_id)
                return await super().run(request)

        return CapturingRuntime(lambda carrier: _result(carrier, raw=raw_completion), **kwargs)

    state = await execute_run(spec_path, repo_root=tmp_path, runtime_factory=factory)

    assert state["submitted"] == [case["case_id"] for case in cases]
    assert state["completed"] == state["submitted"]
    assert state["scored"] == []
    assert len(set(contexts)) == len(cases)
    assert len(set(threads)) == len(cases)


@pytest.mark.asyncio
async def test_apparatus_failure_stops_before_next_claim(tmp_path: Path) -> None:
    spec_path, cases = _build_family(tmp_path)

    def failure(carrier: Any) -> ResearchRunResult:
        return ResearchRunResult(
            status=RunStatus.APPARATUS_FAILURE,
            config=carrier.runtime_config,
            request=carrier.request,
            metrics=RunMetrics(model_calls=1),
            failure=ApparatusFailure(kind=FailureKind.PROVIDER, message="offline"),
            invocation_started=True,
            terminal_phase=TerminalPhase.GRAPH_EXCEPTION,
            accounting_available=True,
        )

    state = await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=lambda **kwargs: _Runtime(failure, **kwargs),
    )
    assert state["submitted"] == [cases[0]["case_id"]]
    assert state["still_sealed"] == [cases[1]["case_id"]]
    assert state["stopped"] is True


@pytest.mark.asyncio
async def test_authorized_resume_is_append_only_and_runs_only_remaining_cases(
    tmp_path: Path,
) -> None:
    spec_path, cases = _build_family(
        tmp_path,
        model="synthetic-model-16k",
        context_window_tokens=16384,
    )

    def failure(carrier: Any) -> ResearchRunResult:
        return ResearchRunResult(
            status=RunStatus.APPARATUS_FAILURE,
            config=carrier.runtime_config,
            request=carrier.request,
            metrics=RunMetrics(model_calls=1),
            failure=ApparatusFailure(kind=FailureKind.PROVIDER, message="offline"),
            invocation_started=True,
            terminal_phase=TerminalPhase.GRAPH_EXCEPTION,
            accounting_available=True,
        )

    stopped = await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=lambda **kwargs: _Runtime(failure, **kwargs),
    )
    first_outcome = next(
        (tmp_path / "lab/eval_v2/runs/synthetic-case-brief-run/outcomes/cases").glob("*.json")
    )
    first_outcome_bytes = first_outcome.read_bytes()
    invoked: list[str] = []

    def resumed_factory(**kwargs: Any) -> _Runtime:
        invoked.append(kwargs["case"].case_id)
        return _Runtime(lambda carrier: _result(carrier, raw="not-json"), **kwargs)

    resumed = await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=resumed_factory,
        resume_after_apparatus=True,
    )

    assert stopped["blocking_apparatus_case_id"] == cases[0]["case_id"]
    assert invoked == [cases[1]["case_id"]]
    assert resumed["submitted"] == [case["case_id"] for case in cases]
    assert resumed["stopped"] is False
    assert resumed["resumption_count"] == 1
    assert first_outcome.read_bytes() == first_outcome_bytes
    resumption = json.loads(
        next(
            (tmp_path / "lab/eval_v2/runs/synthetic-case-brief-run/outcomes/resumptions").glob(
                "*.json"
            )
        ).read_bytes()
    )
    assert resumption["apparatus_case_id"] == cases[0]["case_id"]
    assert resumption["resume_from_case_id"] == cases[1]["case_id"]
    assert resumption["capacity_attestation"]["context_window_tokens"] == 16384
    assert resumption["capacity_attestation"]["case_ids"] == [cases[1]["case_id"]]
    provider_attestation = resumption["provider_execution_attestation"]
    assert provider_attestation["schema_version"] == "provider-execution-attestation/v1"
    assert provider_attestation["provider"] == "synthetic"
    assert provider_attestation["settings"] == {}

    provider_attestation["settings"]["tampered"] = "true"
    resumption_path = next(
        (tmp_path / "lab/eval_v2/runs/synthetic-case-brief-run/outcomes/resumptions").glob("*.json")
    )
    resumption_path.write_text(json.dumps(resumption), encoding="utf-8")
    with pytest.raises(ValueError, match="provider execution attestation"):
        reconcile_run(preflight_run_spec(spec_path, repo_root=tmp_path, require_all_sealed=False))


def test_local_provider_execution_attestation_pins_ollama_process_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "lab.eval_v2.successor_case_brief._ollama_version",
        lambda: "0.32.15",
    )
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="local-model",
        provider="local_openai_compatible",
        provider_implementation="ollama",
        endpoint="http://127.0.0.1:11434/v1",
        model_digest="d" * 64,
        tool_names=CASE_BRIEF_TOOL_NAMES,
        system_prompt="system",
        decoding=DecodingConfig(temperature=0.0, top_p=1.0, top_k=None, seed=42),
        max_model_calls=4,
        max_total_tokens=4096,
        context_window_tokens=16384,
        timeout_seconds=30.0,
    )
    settings = {
        "LLAMA_ARG_CACHE_RAM": "0",
        "LLAMA_ARG_CTX_CHECKPOINTS": "0",
        "OLLAMA_CONTEXT_LENGTH": "16384",
        "OLLAMA_FLASH_ATTENTION": "false",
        "OLLAMA_GO_TEMPLATE": "true",
        "OLLAMA_GPU_OVERHEAD": "0",
        "OLLAMA_KEEP_ALIVE": "5m",
        "OLLAMA_KV_CACHE_TYPE": "f16",
        "OLLAMA_LLM_LIBRARY": "vulkan",
        "OLLAMA_MAX_LOADED_MODELS": "1",
        "OLLAMA_NUM_PARALLEL": "1",
        "OLLAMA_SCHED_SPREAD": "false",
        "OLLAMA_VULKAN": "true",
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)

    attestation = _provider_execution_attestation(config)

    assert attestation["provider"] == "local_openai_compatible"
    assert attestation["endpoint"] == "http://127.0.0.1:11434/v1"
    assert attestation["model_digest"] == "d" * 64
    assert attestation["context_window_tokens"] == 16384
    assert attestation["implementation"] == {"name": "ollama", "version": "0.32.15"}
    assert attestation["settings"] == settings
    digest = attestation.pop("attestation_sha256")
    assert (
        digest
        == hashlib.sha256(
            json.dumps(attestation, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    )

    monkeypatch.setenv("LLAMA_ARG_CTX_CHECKPOINTS", "32")
    with pytest.raises(ValueError, match="active provider execution settings changed"):
        _assert_provider_execution_matches(config, attestation | {"attestation_sha256": digest})


def test_local_provider_execution_attestation_requires_implementation_identity() -> None:
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="local-model",
        provider="local_openai_compatible",
        endpoint="http://127.0.0.1:9000/v1",
        model_digest="e" * 64,
        tool_names=CASE_BRIEF_TOOL_NAMES,
        system_prompt="system",
        decoding=DecodingConfig(temperature=0.0, top_p=1.0, top_k=None, seed=42),
        max_model_calls=4,
        max_total_tokens=4096,
        context_window_tokens=16384,
        timeout_seconds=30.0,
    )

    with pytest.raises(ValueError, match="pin provider_implementation"):
        _provider_execution_attestation(config)


@pytest.mark.asyncio
async def test_resumed_run_rejects_provider_drift_before_next_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec_path, cases = _build_family(
        tmp_path,
        model="synthetic-model-16k",
        context_window_tokens=16384,
    )

    def failure(carrier: Any) -> ResearchRunResult:
        return ResearchRunResult(
            status=RunStatus.APPARATUS_FAILURE,
            config=carrier.runtime_config,
            request=carrier.request,
            metrics=RunMetrics(model_calls=1),
            failure=ApparatusFailure(kind=FailureKind.PROVIDER, message="offline"),
            invocation_started=True,
            terminal_phase=TerminalPhase.GRAPH_EXCEPTION,
            accounting_available=True,
        )

    await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=lambda **kwargs: _Runtime(failure, **kwargs),
    )
    prepared = preflight_run_spec(spec_path, repo_root=tmp_path, require_all_sealed=False)
    stopped = reconcile_run(prepared)
    capacity = _context_capacity_attestation((prepared.cases[1],), prepared.runtime_config)
    assert capacity is not None
    _append_resumption(prepared, stopped, capacity)
    expected = _provider_execution_attestation(prepared.runtime_config)
    drifted = dict(expected)
    drifted["attestation_sha256"] = "0" * 64
    monkeypatch.setattr(
        "lab.eval_v2.successor_case_brief._provider_execution_attestation",
        lambda config: drifted,
    )

    with pytest.raises(ValueError, match="active provider execution settings changed"):
        await execute_run(
            spec_path,
            repo_root=tmp_path,
            runtime_factory=lambda **kwargs: _Runtime(
                lambda carrier: _result(carrier, raw="not-json"), **kwargs
            ),
        )

    state = reconcile_run(prepared)
    assert state["submitted"] == [cases[0]["case_id"]]
    assert state["still_sealed"] == [cases[1]["case_id"]]


@pytest.mark.asyncio
async def test_resume_rejects_oversized_remaining_context_before_claim(tmp_path: Path) -> None:
    spec_path, cases = _build_family(
        tmp_path,
        model="synthetic-model-16k",
        context_window_tokens=16384,
        oversized_case=2,
    )

    def failure(carrier: Any) -> ResearchRunResult:
        return ResearchRunResult(
            status=RunStatus.APPARATUS_FAILURE,
            config=carrier.runtime_config,
            request=carrier.request,
            metrics=RunMetrics(model_calls=1),
            failure=ApparatusFailure(kind=FailureKind.PROVIDER, message="offline"),
            invocation_started=True,
            terminal_phase=TerminalPhase.GRAPH_EXCEPTION,
            accounting_available=True,
        )

    prepared = preflight_run_spec(spec_path, repo_root=tmp_path, require_all_sealed=False)
    first_case = prepared.cases[0]
    claim = claim_exposure_candidate(
        prepared.spec["exposure_ledger"],
        first_case.case_id,
        spec_snapshot=prepared.spec_reference,
        run_id=str(prepared.spec["run_id"]),
        repo_root=tmp_path,
    )
    request = ResearchRequest(
        prompt=first_case.prompt,
        thread_id="synthetic-stop",
    )
    carrier = SimpleNamespace(
        runtime_config=prepared.runtime_config,
        request=request,
    )
    write_outcome(
        prepared,
        case=first_case,
        claim=claim,
        ownership="apparatus",
        outcome_kind="runtime_or_provider_without_completion",
        completion_recovered=False,
        raw_completion=None,
        runtime_result=failure(carrier),
        error="offline",
    )

    with pytest.raises(ValueError, match="context capacity"):
        await execute_run(
            spec_path,
            repo_root=tmp_path,
            runtime_factory=lambda **kwargs: _Runtime(
                lambda carrier: _result(carrier, raw="not-json"), **kwargs
            ),
            resume_after_apparatus=True,
        )

    state = reconcile_run(prepared)
    assert state["submitted"] == [cases[0]["case_id"]]
    assert state["still_sealed"] == [cases[1]["case_id"]]
    assert state["resumption_count"] == 0


@pytest.mark.asyncio
async def test_future_record_leak_is_apparatus_owned_and_stops(tmp_path: Path) -> None:
    spec_path, cases = _build_family(tmp_path)
    state = await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=lambda **kwargs: _Runtime(
            lambda carrier: _result(carrier, raw="{}", leak=True), **kwargs
        ),
    )
    assert state["submitted"] == [cases[0]["case_id"]]
    assert state["still_sealed"] == [cases[1]["case_id"]]
    outcome_dir = tmp_path / "lab/eval_v2/runs/synthetic-case-brief-run/outcomes/cases"
    outcome = next(outcome_dir.glob("*.json"))
    assert json.loads(outcome.read_bytes())["ownership"] == "apparatus"


@pytest.mark.asyncio
async def test_claim_is_durable_before_runtime_invocation(tmp_path: Path) -> None:
    spec_path, cases = _build_family(tmp_path, count=1)
    observed = []

    class ClaimCheckingRuntime(_Runtime):
        async def run(self, request: Any) -> ResearchRunResult:
            audit = audit_exposure_cohort(
                preflight_run_spec(spec_path, repo_root=tmp_path, require_all_sealed=False).spec[
                    "exposure_ledger"
                ],
                [cases[0]["case_id"]],
                repo_root=tmp_path,
                require_current_head=True,
            )
            observed.extend(audit["overlapping_candidate_ids"])
            return await super().run(request)

    await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=lambda **kwargs: ClaimCheckingRuntime(
            lambda carrier: _result(carrier, raw="not-json"), **kwargs
        ),
    )
    assert observed == [cases[0]["case_id"]]


@pytest.mark.asyncio
async def test_valid_brief_scores_and_outcome_duplicate_or_tamper_fails(tmp_path: Path) -> None:
    spec_path, cases = _build_family(tmp_path, count=1)
    state = await execute_run(
        spec_path,
        repo_root=tmp_path,
        runtime_factory=lambda **kwargs: _Runtime(
            lambda carrier: _result(carrier, raw=_brief(carrier)), **kwargs
        ),
    )
    assert state["scored"] == [cases[0]["case_id"]]
    prepared = preflight_run_spec(spec_path, repo_root=tmp_path, require_all_sealed=False)
    outcome_path = next((prepared.outcome_root / "cases").glob("*.json"))
    duplicate = outcome_path.with_name("duplicate.json")
    duplicate.write_bytes(outcome_path.read_bytes())
    with pytest.raises(ValueError, match="duplicate outcome"):
        reconcile_run(prepared)
    duplicate.unlink()
    payload = json.loads(outcome_path.read_bytes())
    payload["scientific_manifest_sha256"] = "0" * 64
    outcome_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="outcome journal does not bind"):
        reconcile_run(prepared)


def test_write_outcome_rejects_duplicate_for_same_claim(tmp_path: Path) -> None:
    spec_path, _ = _build_family(tmp_path, count=1)
    prepared: PreparedRun = preflight_run_spec(spec_path, repo_root=tmp_path)
    case = prepared.cases[0]
    from lab.eval_v2.exposure_ledger import claim_exposure_candidate

    claim = claim_exposure_candidate(
        prepared.spec["exposure_ledger"],
        case.case_id,
        spec_snapshot=prepared.spec_reference,
        run_id=str(prepared.spec["run_id"]),
        repo_root=tmp_path,
    )
    request = type("RequestCarrier", (), {})
    result = ResearchRunResult(
        status=RunStatus.COMPLETED,
        config=prepared.runtime_config,
        request={"prompt": "x", "thread_id": "t", "metadata": {}},
        final_text="{}",
        raw_final_assistant_content="{}",
        completion_provenance=CompletionProvenance.ASSISTANT_MESSAGE,
        metrics=RunMetrics(model_calls=1),
        invocation_started=True,
        terminal_phase=TerminalPhase.COMPLETED,
        accounting_available=True,
    )
    del request
    kwargs = {
        "case": case,
        "claim": claim,
        "ownership": "model",
        "outcome_kind": "malformed_case_brief",
        "completion_recovered": True,
        "raw_completion": "{}",
        "runtime_result": result,
    }
    write_outcome(prepared, **kwargs)
    with pytest.raises(ValueError, match="duplicate outcome"):
        write_outcome(prepared, **kwargs)


def test_reconcile_adopts_one_outcome_persisted_before_its_journal_entry(
    tmp_path: Path,
) -> None:
    spec_path, _ = _build_family(tmp_path, count=1)
    prepared = preflight_run_spec(spec_path, repo_root=tmp_path)
    case = prepared.cases[0]
    claim = claim_exposure_candidate(
        prepared.spec["exposure_ledger"],
        case.case_id,
        spec_snapshot=prepared.spec_reference,
        run_id=str(prepared.spec["run_id"]),
        repo_root=tmp_path,
    )
    result = ResearchRunResult(
        status=RunStatus.COMPLETED,
        config=prepared.runtime_config,
        request={"prompt": "x", "thread_id": "t", "metadata": {}},
        final_text="{}",
        raw_final_assistant_content="{}",
        completion_provenance=CompletionProvenance.ASSISTANT_MESSAGE,
        metrics=RunMetrics(model_calls=1),
        invocation_started=True,
        terminal_phase=TerminalPhase.COMPLETED,
        accounting_available=True,
    )
    write_outcome(
        prepared,
        case=case,
        claim=claim,
        ownership="model",
        outcome_kind="malformed_case_brief",
        completion_recovered=True,
        raw_completion="{}",
        runtime_result=result,
    )
    journal_entry = next((prepared.outcome_root / "journal").glob("*.json"))
    journal_entry.unlink()

    state = reconcile_run(prepared)

    assert state["submitted"] == [case.case_id]
    assert state["outcome_count"] == 1
    assert state["journal_count"] == 1
