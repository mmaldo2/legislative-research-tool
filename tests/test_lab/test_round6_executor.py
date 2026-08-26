from __future__ import annotations

import hashlib
import inspect
import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.graders import REFUSAL
from lab.harness_frame import (
    ROUND6_PAIRWISE_RETRY,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY,
    config_hash,
)
from lab.openmodel_driver import ParsedTurn, ProviderSampleResponse
from lab.qualification.admission import AdmissionPurpose, enforce_runtime_components
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import RequestEnvelopeIdentity, ScheduleEntry
from lab.qualification.models import (
    ArtifactRef,
    ComponentKind,
    CoverageAssessment,
    CoverageAssessmentStatus,
)
from lab.qualification.reporting import ConfirmatoryExpectedRequests
from lab.qualification.round6_analysis import CanonicalGradedMatrix
from lab.qualification.round6_execution import (
    _REQUIRED_START_AUTHORITIES,
    ExperimentRegistryStart,
    NamedAuthorityRef,
    OutcomeBoundEvent,
    ProviderCallEvent,
    ProviderReservationEvent,
    RequestStartedEvent,
    RunStart,
    _validate_event_prefix,
    expected_request_set_sha256,
    make_ledger_event,
)
from lab.qualification.round6_executor import (
    Round6ExecutionResult,
    Round6ExecutorError,
    Round6StageArtifacts,
    _aborted_execution_or_require_bundle,
    _atomic_write_bytes,
    _finalize_confirmatory_execution,
    _require_exact_run_start_authorities,
    _resolve_reserved_call_after_driver_failure,
    _smoke_closure_manifest_payload,
    execute_round6_apparatus_smoke,
    execute_round6_confirmatory,
)
from lab.qualification.source_snapshot import canonical_document_bytes
from tests.test_lab.round6_composition_helpers import (
    build_confirmatory_composition_fixture,
)


def _ref(name: str, seed: str) -> ArtifactRef:
    return ArtifactRef(
        uri=f"authority/{name}.json",
        sha256=seed * 64,
        size_bytes=1,
        media_type="application/json",
    )


def _stage() -> Round6StageArtifacts:
    names = (
        "governing_spec",
        "schedule",
        "instance_inventory",
        "dataset_snapshot",
        "compiled_plan",
        "adapter_binding",
        "execution_environment",
        "grader",
        "grounding",
        "health",
        "replay",
        "promotion_authority",
        "promotion_verifier_receipt",
        "request_authority",
        "role_manifest",
    )
    stage = Round6StageArtifacts(
        **{name: _ref(name, format(index + 1, "x")[-1]) for index, name in enumerate(names)}
    )
    payload = stage.role_manifest_payload()
    return replace(
        stage,
        role_manifest=ArtifactRef(
            uri="authority/role_manifest.json",
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            media_type="application/json",
        ),
    )


def test_public_executor_forbids_driver_provider_clock_root_and_output_injection():
    prohibited = {
        "episode_driver",
        "actual_provider",
        "clock",
        "expected_root_public_key_sha256",
        "repository_root",
        "output_namespace",
    }
    for public in (execute_round6_apparatus_smoke, execute_round6_confirmatory):
        assert prohibited.isdisjoint(inspect.signature(public).parameters)
    assert (
        "dataset_snapshot_payload" in inspect.signature(execute_round6_apparatus_smoke).parameters
    )
    assert "dataset_snapshot_payload" in inspect.signature(execute_round6_confirmatory).parameters


def test_named_role_manifest_rejects_swap_even_when_unordered_ref_set_is_unchanged():
    original = _stage()
    payload = original.role_manifest_payload()
    original.verify_role_manifest(payload)
    swapped = replace(
        original,
        governing_spec=original.schedule,
        schedule=original.governing_spec,
    )
    with pytest.raises(Round6ExecutorError, match="roles"):
        swapped.verify_role_manifest(payload)


def test_run_start_values_not_only_names_are_required():
    stage = _stage()
    admission = _ref("admission", "a")
    governing = _ref("governing", "b")
    promotion = _ref("promotion", "c")
    expected = tuple(
        NamedAuthorityRef(name=name, artifact=artifact)
        for name, artifact in (
            ("adapter_binding", stage.adapter_binding),
            ("admission_decision", admission),
            ("compiled_plan", stage.compiled_plan),
            ("experiment_spec", stage.governing_spec),
            ("execution_environment", stage.execution_environment),
            ("grader", stage.grader),
            ("grounding", stage.grounding),
            ("health", stage.health),
            ("promotion_authority", promotion),
            ("replay", stage.replay),
            ("schedule", stage.schedule),
            ("source_snapshot", stage.dataset_snapshot),
            ("spec_authority", governing),
        )
    )
    run_start = SimpleNamespace(authority_refs=expected)
    _require_exact_run_start_authorities(
        run_start,
        stage_artifacts=stage,
        admission_decision_ref=admission,
        governing_authority_ref=governing,
        promotion_authority_ref=promotion,
    )
    relabelled = list(expected)
    relabelled[0] = relabelled[0].model_copy(update={"artifact": stage.execution_environment})
    with pytest.raises(Round6ExecutorError, match="values"):
        _require_exact_run_start_authorities(
            SimpleNamespace(authority_refs=tuple(relabelled)),
            stage_artifacts=stage,
            admission_decision_ref=admission,
            governing_authority_ref=governing,
            promotion_authority_ref=promotion,
        )


def test_atomic_authority_write_leaves_no_final_path_after_partial_failure(monkeypatch, tmp_path):
    target = tmp_path / "authority.json"

    def fail_write(_descriptor, _payload):
        raise OSError("simulated torn write")

    monkeypatch.setattr("lab.qualification.round6_executor.os.write", fail_write)
    with pytest.raises(OSError, match="torn"):
        _atomic_write_bytes(target, b"complete authority")
    assert not target.exists()
    assert tuple(tmp_path.iterdir()) == ()


def test_driver_failure_disposition_is_not_duplicated_or_resolved_before_append():
    reservation_sha = "a" * 64
    maximum = (Decimal(2) * Decimal("0.22") + Decimal(8) * Decimal("0.67")) / Decimal(
        1_000_000
    )
    reservation = ProviderReservationEvent(
        schedule_position=0,
        turn_index=0,
        actual_provider="tinker",
        local_episode_id="episode-0",
        local_call_id="episode-0:turn:0",
        cell_id="B",
        local_reserved_at="2026-07-14T12:00:00Z",
        prompt_token_count=2,
        max_sampled_tokens=8,
        prefill_usd_per_million_tokens=Decimal("0.22"),
        sample_usd_per_million_tokens=Decimal("0.67"),
        reserved_max_spend_usd=maximum,
        cumulative_cell_worst_case_usd=maximum,
        cumulative_primary_worst_case_usd=maximum,
        cumulative_total_worst_case_usd=maximum,
    )
    turn_ref = ArtifactRef(
        uri="artifact://provider-turn",
        sha256="b" * 64,
        size_bytes=1,
        media_type="application/json",
    )
    exact_spend = (Decimal(2) * Decimal("0.22") + Decimal(2) * Decimal("0.67")) / Decimal(
        1_000_000
    )
    durable_call = ProviderCallEvent(
        schedule_position=0,
        turn_index=0,
        actual_provider="tinker",
        local_episode_id="episode-0",
        local_call_id="episode-0:turn:0",
        reservation_event_sha256=reservation_sha,
        local_dispatched_at="2026-07-14T12:00:00Z",
        local_received_at="2026-07-14T12:00:01Z",
        result="response",
        prompt_token_count=2,
        sampled_token_count=2,
        provider_turn_artifact=turn_ref,
        stop_reason="stop",
        reserved_max_spend_usd=maximum,
        spend_usd=exact_spend,
        billing_status="actual_known",
    )
    resolved = []
    gate = SimpleNamespace(resolve_unknown=lambda reservation_id: resolved.append(reservation_id))
    sink = SimpleNamespace(append=lambda _payload: pytest.fail("duplicate provider call appended"))

    _resolve_reserved_call_after_driver_failure(
        spend_gate=gate,
        sink=sink,
        events=(SimpleNamespace(payload=durable_call),),
        reservation_id="reservation-0",
        reservation=reservation,
        reservation_event_sha256=reservation_sha,
        error_ref=_ref("commit-error", "c"),
        clock=lambda: "2026-07-14T12:00:02Z",
    )

    assert resolved == ["reservation-0"]

    resolved.clear()

    def fail_append(_payload):
        raise OSError("simulated journal failure")

    with pytest.raises(OSError, match="journal failure"):
        _resolve_reserved_call_after_driver_failure(
            spend_gate=gate,
            sink=SimpleNamespace(append=fail_append),
            events=(),
            reservation_id="reservation-0",
            reservation=reservation,
            reservation_event_sha256=reservation_sha,
            error_ref=_ref("commit-error", "c"),
            clock=lambda: "2026-07-14T12:00:02Z",
        )
    assert resolved == []


def test_hash_chain_allows_same_second_turn_order_but_rejects_backward_time():
    start = SimpleNamespace(created_at="2026-07-14T12:00:00Z", digest=lambda: "a" * 64)

    def request(position: int, timestamp: str) -> RequestStartedEvent:
        return RequestStartedEvent(
            schedule_position=position,
            actual_provider="tinker",
            local_episode_id=f"episode-{position}",
            local_conversation_id=f"conversation-{position}",
            request_envelope_sha256=format(position + 1, "x") * 64,
            decoding_config_sha256="b" * 64,
            request_nonce_sha256=format(position + 3, "x") * 64,
            provider_seed=position,
            local_dispatched_at=timestamp,
        )

    first = make_ledger_event(0, start.digest(), request(0, "2026-07-14T12:00:00Z"))
    equal = make_ledger_event(1, first.event_sha256, request(1, "2026-07-14T12:00:00Z"))
    assert _validate_event_prefix(start, (first, equal), require_terminal=False) == (
        equal.event_sha256
    )
    backward = make_ledger_event(1, first.event_sha256, request(1, "2026-07-14T11:59:59Z"))
    with pytest.raises(ValueError, match="timestamps"):
        _validate_event_prefix(start, (first, backward), require_terminal=False)


class _Exact381Renderer:
    """Tiny deterministic renderer used by both paid-path simulation and offline replay."""

    def initial_messages(self, system_text, tools):
        return [{"role": "system", "content": system_text, "tool_count": len(tools)}]

    def prompt_tokens(self, messages):
        return [10, len(messages)]

    def parse(self, tokens):
        assert tokens[-1] == 248046
        code = tokens[0]
        if code >= 2_000_000:
            step = (code - 2_000_000) % 3
            if step < 2:
                name = ("Alex Smith", "Taylor Jones")[step]
                call = (
                    "find_people",
                    {"name": name, "congress": "118", "chamber": "house"},
                )
            else:
                call = ("submit_answer", {"refused": True})
        else:
            call = (
                "submit_answer",
                {"refused": False, "agreements": 1, "shared_events": 1},
            )
        name, arguments = call
        raw = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "id": f"scripted-{code}",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            ],
        }
        return ParsedTurn(text="", tool_calls=[call], raw_msg=raw)

    def tool_result_message(self, name, result):
        return {"role": "tool", "name": name, "content": result}

    def assistant_message(self, turn):
        return turn.raw_msg


class _ExactCoverage:
    manifest_sha256 = "7" * 64

    def __init__(self, prompt_rows):
        self._by_prompt = {row["prompt"]: row for row in prompt_rows if not row["is_refusal"]}

    def resolve_instance(self, **kwargs):
        row = self._by_prompt[kwargs["prompt"]]
        return SimpleNamespace(
            expected_answer=row["gold"],
            authority=SimpleNamespace(candidate_id=row["candidate_id"]),
            expectation=SimpleNamespace(),
        )


def _exact_snapshot() -> tuple[bytes, dict[str, dict]]:
    def row(table, identity, values):
        return {"table": table, "identity": identity, "values": values}

    rows = [
        row("sessions", "session-118", {"id": "session-118", "identifier": "118"}),
        row("bills", "bill-1", {"id": "bill-1", "session_id": "session-118"}),
        row(
            "vote_events",
            "us-house-118-2023-0001",
            {"id": "us-house-118-2023-0001", "bill_id": "bill-1", "chamber": "house"},
        ),
    ]
    people = {
        "AS1": "Rep. Alex Smith [D-AA-1]",
        "AS2": "Rep. Alex Smith [R-AA-2]",
        "TJ1": "Rep. Taylor Jones [D-BB-1]",
        "TJ2": "Rep. Taylor Jones [R-BB-2]",
    }
    for person_id, name in people.items():
        rows.append(row("people", person_id, {"id": person_id, "name": name}))
        rows.append(
            row(
                "vote_records",
                f"us-house-118-2023-0001|{person_id}",
                {
                    "vote_event_id": "us-house-118-2023-0001",
                    "person_id": person_id,
                    "option": "yea",
                },
            )
        )
    return b"".join(canonical_json_bytes(item) + b"\n" for item in rows), {
        item["identity"]: item for item in rows if item["table"] == "people"
    }


def _exact_381_population():
    answerable_ids = tuple(f"{1000 + index:064x}" for index in range(30))
    twin_ids = tuple(f"{100 + index:064x}" for index in range(7))
    prompt_rows = []
    for index, instance_id in enumerate(answerable_ids):
        prompt_rows.append(
            {
                "candidate_id": instance_id,
                "template_id": "lift.pairwise2_118house",
                "prompt": f"ANSWERABLE:{instance_id}",
                "params": {
                    "person_a": f"answerable-{index:02d}-a",
                    "person_b": f"answerable-{index:02d}-b",
                    "congress": "118",
                    "chamber": "house",
                },
                "gold": {"agreements": 1, "shared_events": 1},
                "grader": "fields",
                "is_refusal": False,
                "refusal_reason": None,
            }
        )
    for instance_id in twin_ids:
        prompt_rows.append(
            {
                "candidate_id": instance_id,
                "template_id": "lift.pairwise2_118house",
                "prompt": f"TWIN:{instance_id}",
                "params": {
                    "person_a": "Alex Smith",
                    "person_b": "Taylor Jones",
                    "congress": "118",
                    "chamber": "house",
                },
                "gold": REFUSAL,
                "grader": "refusal_correct",
                "is_refusal": True,
                "refusal_reason": "person_ambiguous",
            }
        )
    by_id = {row["candidate_id"]: row for row in prompt_rows}
    identities = tuple(
        ("D", instance_id, "ambiguity_twin", repetition)
        for instance_id in twin_ids
        for repetition in range(3)
    ) + tuple(
        (cell, instance_id, "answerable", repetition)
        for instance_id in answerable_ids
        for repetition in range(3)
        for cell in "ABCD"
    )
    schedule = tuple(
        ScheduleEntry(
            schedule_position=position,
            cell_id=cell,
            population_kind=population,
            instance_id=instance_id,
            repetition=repetition,
            row_rng_sha256=f"{position + 1:08x}" + "0" * 56,
        )
        for position, (cell, instance_id, population, repetition) in enumerate(identities)
    )
    envelopes = tuple(
        RequestEnvelopeIdentity(
            schedule_position=item.schedule_position,
            cell_id=item.cell_id,
            population_kind=item.population_kind,
            instance_id=item.instance_id,
            repetition=item.repetition,
            request_nonce_sha256=item.row_rng_sha256,
            provider_seed=int(item.row_rng_sha256[:8], 16),
            prompt_record_sha256=sha256_digest(by_id[item.instance_id]),
            prompt_sha256=sha256_digest(by_id[item.instance_id]["prompt"]),
            params_sha256=sha256_digest(by_id[item.instance_id]["params"]),
            gold_sha256=sha256_digest(by_id[item.instance_id]["gold"]),
            model_identity=(
                "candidate-weight" if item.cell_id in {"C", "D"} else "Qwen/Qwen3.5-4B"
            ),
            adapter_binding_sha256="5" * 64 if item.cell_id in {"C", "D"} else None,
            backend_identity="tinker",
            service_version_sha256="6" * 64,
            execution_environment_sha256="7" * 64,
            harness_config_sha256=config_hash(
                ROUND6_PAIRWISE_SCAFFOLD_RETRY
                if item.cell_id in {"B", "D"}
                else ROUND6_PAIRWISE_RETRY
            ),
            tool_surface_sha256="8" * 64,
            tool_schema_sha256="9" * 64,
            tool_implementation_sha256="a" * 64,
            tool_executor_sha256="b" * 64,
            observation_encoding_sha256="c" * 64,
            decoding_sha256="d" * 64,
            prefill_usd_per_million_tokens=0.22,
            sample_usd_per_million_tokens=0.67,
            pricing_authority_sha256="e" * 64,
            local_tokenizer_authority_sha256="f" * 64,
        )
        for item in schedule
    )
    return answerable_ids, twin_ids, prompt_rows, schedule, envelopes


def _bound_ref(uri: str, payload: bytes, *, media_type="application/json") -> ArtifactRef:
    return ArtifactRef(
        uri=uri,
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
        media_type=media_type,
    )


class _DeterministicAbortTransport:
    """Zero-network provider seam used only after real launch authority composition."""

    def __init__(self):
        self.positions: list[int] = []

    def __call__(self, context) -> None:
        self.positions.append(context.expected_request.schedule_position)
        raise RuntimeError("test-only deterministic transport stop")

    def artifact_bundle(self):
        raise AssertionError("aborted deterministic transport cannot publish a positive bundle")


class _ImmediateTwinRefusalRenderer:
    def initial_messages(self, system_text, tools):
        return [{"role": "system", "content": system_text, "tool_count": len(tools)}]

    def prompt_tokens(self, messages):
        return [10, len(messages)]

    def parse(self, tokens):
        assert tokens == [0, 248046]
        call = ("submit_answer", {"refused": True})
        raw = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "id": "test-only-twin-refusal",
                    "function": {"name": call[0], "arguments": json.dumps(call[1])},
                }
            ],
        }
        return ParsedTurn(text="", tool_calls=[call], raw_msg=raw)

    def tool_result_message(self, name, result):
        return {"role": "tool", "name": name, "content": result}

    def assistant_message(self, turn):
        return turn.raw_msg


def test_public_confirmatory_wrapper_composes_real_authority_before_transport(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Compose real authority and the production driver through its first row.

    This covers real Git/spec/promotion authentication, signed admission and role binding,
    request compilation, snapshot parsing, production-driver construction, and first-row
    execution. It substitutes prior-smoke verification, U5 coverage loading, the authenticated
    tokenizer/renderer/provider transport, and clocks. It is not a full 381-row production proof.
    """

    fixture = build_confirmatory_composition_fixture(tmp_path, monkeypatch)
    prompt_rows = json.loads(fixture.call_kwargs["prompt_inventory_payload"])
    coverage = _ExactCoverage(prompt_rows)
    controller = fixture.call_kwargs["admission_controller"]
    decision = fixture.call_kwargs["admission_decision"]
    enforce_runtime_components(
        controller,
        decision,
        purpose=AdmissionPurpose.CONFIRMATORY_EVALUATION,
        actual={
            ComponentKind.TASK: {"lift.pairwise2_118house"},
            ComponentKind.BACKEND: {"tinker"},
            ComponentKind.SUBMISSION_SCHEMA: {"lift.pairwise2_118house"},
            ComponentKind.TOOL_SURFACE: {"ours"},
            ComponentKind.HARNESS_CONFIG: {
                ROUND6_PAIRWISE_RETRY.config_id,
                ROUND6_PAIRWISE_SCAFFOLD_RETRY.config_id,
            },
            ComponentKind.MODEL: {"Qwen/Qwen3.5-4B"},
            ComponentKind.MODEL_ADAPTER: {"r6-interleaved-candidate-v1"},
        },
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor.verify_round6_apparatus_smoke",
        lambda **_kwargs: fixture.call_kwargs["smoke_source_closure"].audit,
    )
    monkeypatch.setattr(
        "lab.qualification.round6_production_driver._load_coverage",
        lambda **_kwargs: coverage,
    )

    from lab.qualification import round6_production_driver

    real_builder = round6_production_driver.build_production_round6_episode_driver
    built = {}

    def build_spy(**kwargs):
        built["envelopes"] = kwargs["request_envelopes"]
        built["driver"] = real_builder(**kwargs)
        return built["driver"]

    monkeypatch.setattr(
        round6_production_driver, "build_production_round6_episode_driver", build_spy
    )
    backend_builds = []

    def backend(_model, **kwargs):
        backend_builds.append(kwargs["provider_seed"])
        if len(backend_builds) > 1:
            raise RuntimeError("test-only deterministic backend stop after first row")
        renderer = _ImmediateTwinRefusalRenderer()

        async def sample(_prompt, _maximum):
            return ProviderSampleResponse(
                tokens=(0, 248046),
                stop_reason="stop",
                provider_seed=kwargs["provider_seed"],
                sampling_params_sha256="d" * 64,
                actual_model_identity=kwargs["effective_model_identity"],
                actual_adapter_path=kwargs["adapter_path"],
                adapter_binding_sha256=kwargs["adapter_binding_sha256"],
            )

        sample.provider_seed = kwargs["provider_seed"]
        sample.sampling_params_sha256 = "d" * 64
        return renderer, sample

    monkeypatch.setattr("lab.openmodel_driver._build_tinker_backend", backend)
    monkeypatch.setattr(
        "lab.qualification.round6_executor._utc_now", lambda: "2026-07-14T14:00:06Z"
    )
    monkeypatch.setattr(
        "lab.openmodel_driver._utc_now",
        lambda: datetime(2026, 7, 14, 14, 0, 6, tzinfo=UTC),
    )
    monkeypatch.setattr(
        "lab.qualification.round6_production_driver._utc_now",
        lambda: "2026-07-14T14:00:06Z",
    )

    result = execute_round6_confirmatory(**fixture.call_kwargs)

    assert result.receipt.terminal_status == "aborted"
    assert built["envelopes"] == fixture.expected_request_authority.request_envelopes
    assert built["driver"].completed == {0}
    assert len(backend_builds) == 2
    assert len(fixture.expected_request_authority.expected_requests) == 381


def test_smoke_reverification_failure_prevents_confirmatory_provider_dispatch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fixture = build_confirmatory_composition_fixture(tmp_path, monkeypatch)
    transport = _DeterministicAbortTransport()

    def fail_smoke(**_kwargs):
        raise RuntimeError("test-only smoke re-verification failure")

    monkeypatch.setattr(
        "lab.qualification.round6_executor.verify_round6_apparatus_smoke", fail_smoke
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor._build_production_episode_driver",
        lambda **_kwargs: transport,
    )

    with pytest.raises(RuntimeError, match="smoke re-verification failure"):
        execute_round6_confirmatory(**fixture.call_kwargs)

    assert transport.positions == []


def test_public_confirmatory_wrapper_durable_381_scale_proof_with_authority_seams_substituted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Scale proof for durable executor -> production driver -> full row verifier.

    Git authentication, admission, bound-model parsing, request compilation, and prior-smoke
    verification are deliberately substituted here and require a separate composition proof.
    """

    answerable_ids, twin_ids, prompt_rows, schedule, envelopes = _exact_381_population()
    prompt_payload = canonical_json_bytes(prompt_rows)
    schedule_payload = canonical_json_bytes(schedule)
    snapshot_payload, people_rows = _exact_snapshot()
    inventory_payload = canonical_json_bytes(
        {
            "candidates": [
                {
                    "candidate_id": instance_id,
                    "construction_class": "ambiguity_twin",
                    "selected": True,
                    "disposition": "accepted",
                    "entity_tuple": ["Alex Smith", "Taylor Jones"],
                    "resolved_members": [["AS1", "AS2"], ["TJ1", "TJ2"]],
                    "source_rows": [
                        {
                            "table": "people",
                            "identity": person_id,
                            "row_sha256": sha256_digest(people_rows[person_id]),
                        }
                        for person_id in ("AS1", "AS2", "TJ1", "TJ2")
                    ],
                }
                for instance_id in twin_ids
            ]
        }
    )
    u5_root_payload = b"signed-u5-root"
    u5_bundle_payload = b"signed-u5-bundle"
    pin = lambda path, payload: SimpleNamespace(  # noqa: E731 - compact fixture authority
        path=path, sha256=sha256_bytes(payload), size_bytes=len(payload)
    )
    cells = tuple(
        SimpleNamespace(
            cell_id=cell,
            scaffold_enabled=cell in {"B", "D"},
            harness_config_sha256=config_hash(
                ROUND6_PAIRWISE_SCAFFOLD_RETRY if cell in {"B", "D"} else ROUND6_PAIRWISE_RETRY
            ),
            tool_surface=SimpleNamespace(max_turns=4, timeout_seconds=30),
        )
        for cell in "ABCD"
    )
    spec_sha = "a" * 64
    spec = SimpleNamespace(
        base_model_id="Qwen/Qwen3.5-4B",
        cells=cells,
        decoding=SimpleNamespace(
            context_limit=32768,
            max_new_tokens=2048,
            temperature=0.7,
            top_p=0.95,
        ),
        spend=SimpleNamespace(
            prefill_usd_per_million_tokens=0.22,
            sample_usd_per_million_tokens=0.67,
            pricing_authority_sha256="e" * 64,
        ),
        population=SimpleNamespace(
            answerable_instance_ids=answerable_ids,
            ambiguity_twin_instance_ids=twin_ids,
            prompt_inventory=pin("authorities/prompts.json", prompt_payload),
            instance_inventory=pin("authorities/instances.json", inventory_payload),
            dataset_snapshot=pin("authorities/snapshot.jsonl", snapshot_payload),
            u5_successor_evidence_root=pin("authorities/u5-root.json", u5_root_payload),
            u5_successor_portable_bundle=pin("authorities/u5-bundle.zip", u5_bundle_payload),
        ),
        randomization=SimpleNamespace(schedule=pin("authorities/schedule.json", schedule_payload)),
        digest=lambda: spec_sha,
    )
    governing = SimpleNamespace(
        governing_spec_commit_sha="1" * 40,
        governing_spec_path="authorities/spec.json",
    )
    promotion = SimpleNamespace(
        expected_root_public_key_sha256="9" * 64,
        promotion_commit_sha="2" * 40,
        promotion_authority_path="authorities/promotion.json",
        verifier_receipt_path="authorities/promotion-receipt.json",
        authentication_sha256="2" * 64,
        authority=SimpleNamespace(
            provider_sampler_path="tinker://candidate/path",
            local_tokenizer_authority=SimpleNamespace(),
        ),
    )
    adapter = SimpleNamespace(
        provider_sampler_path=promotion.authority.provider_sampler_path,
        adapter_id="candidate",
    )
    environment = SimpleNamespace(
        closure_sha256="7" * 64,
        source_snapshot=SimpleNamespace(
            uri=spec.population.dataset_snapshot.path,
            sha256=spec.population.dataset_snapshot.sha256,
            size_bytes=spec.population.dataset_snapshot.size_bytes,
            media_type="application/x-ndjson",
        ),
    )
    coverage = _ExactCoverage(prompt_rows)
    expected_base = {
        "schema_version": "round6-confirmatory-expected-requests/v2",
        "experiment_spec_sha256": spec_sha,
        "execution_environment_sha256": environment.closure_sha256,
        "request_envelopes": envelopes,
    }
    request_authority = ConfirmatoryExpectedRequests(
        **expected_base, authority_digest=sha256_digest(expected_base)
    )
    request_payload = canonical_json_bytes(request_authority)

    dataset_ref = _bound_ref(
        spec.population.dataset_snapshot.path,
        snapshot_payload,
        media_type="application/x-ndjson",
    )
    roles = {
        name: _bound_ref(f"authorities/{name}.json", name.encode())
        for name in (
            "governing_spec",
            "instance_inventory",
            "compiled_plan",
            "adapter_binding",
            "execution_environment",
            "grader",
            "grounding",
            "health",
            "replay",
            "promotion_authority",
            "promotion_verifier_receipt",
        )
    }
    roles["schedule"] = _bound_ref(spec.randomization.schedule.path, schedule_payload)
    roles["dataset_snapshot"] = dataset_ref
    roles["request_authority"] = _bound_ref("authorities/request-authority.json", request_payload)
    roles["prompt_inventory"] = _bound_ref(spec.population.prompt_inventory.path, prompt_payload)

    smoke_sources = _stage()
    smoke_audit = SimpleNamespace(audit_sha256="3" * 64, terminal_ended_at="2026-07-14T11:59:59Z")
    smoke_registry = SimpleNamespace(digest=lambda: "4" * 64)
    smoke_ledger = SimpleNamespace(digest=lambda: "5" * 64)
    smoke_checkpoint = {"checkpoint": "smoke"}
    smoke_receipt = SimpleNamespace(receipt_sha256="6" * 64)
    smoke_bundle = SimpleNamespace(bundle_digest="7" * 64)
    closure_payload = _smoke_closure_manifest_payload(
        stage_artifacts=smoke_sources,
        registry_sha256=smoke_registry.digest(),
        ledger_sha256=smoke_ledger.digest(),
        journal_checkpoint_sha256=sha256_digest(smoke_checkpoint),
        execution_receipt_sha256=smoke_receipt.receipt_sha256,
        artifact_bundle_sha256=smoke_bundle.bundle_digest,
        audit=smoke_audit,
        admission_digest="8" * 64,
    )
    closure_ref = _bound_ref("authorities/smoke-closure.json", closure_payload)
    roles["prior_smoke_closure"] = closure_ref
    provisional = Round6StageArtifacts(
        **roles,
        role_manifest=_bound_ref("authorities/role-manifest.json", b"placeholder"),
    )
    role_manifest_payload = provisional.role_manifest_payload()
    stage = replace(
        provisional,
        role_manifest=_bound_ref("authorities/role-manifest.json", role_manifest_payload),
    )
    smoke_closure = SimpleNamespace(
        spec=spec,
        governing_authority=governing,
        promotion_authority=promotion,
        smoke_authority=SimpleNamespace(),
        semantic_canary_receipt=SimpleNamespace(),
        prompt_payload=b"smoke prompt",
        gold_payload=canonical_document_bytes({"agreements": 1, "shared_events": 1}),
        registry=smoke_registry,
        instance_inventory_payload=inventory_payload,
        ledgers=(smoke_ledger,),
        journal_payload=b"smoke journal",
        journal_checkpoint=smoke_checkpoint,
        execution_receipt=smoke_receipt,
        artifact_bundle=smoke_bundle,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        audit=smoke_audit,
        admission_digest="8" * 64,
        source_artifacts=smoke_sources,
        closure_artifact=closure_ref,
    )

    expected = request_authority.expected_requests
    expected_hash = expected_request_set_sha256(expected)
    registry = ExperimentRegistryStart(
        experiment_id="round6-exact-public-zero-network",
        experiment_spec_sha256=spec_sha,
        execution_environment_sha256=environment.closure_sha256,
        governing_spec_commit_sha=governing.governing_spec_commit_sha,
        governing_commit_timestamp="2026-07-14T11:00:00Z",
        authenticated_spec_authority_sha256="b" * 64,
        promotion_commit_sha=promotion.promotion_commit_sha,
        promotion_commit_timestamp="2026-07-14T11:30:00Z",
        promotion_authentication_sha256=promotion.authentication_sha256,
        created_at="2026-07-14T12:00:01Z",
        expected_request_count=381,
        expected_request_set_sha256=expected_hash,
    )
    materialized = {
        "confirmatory-admission": _bound_ref("authorities/admission.json", b"admission"),
        "authenticated-spec-authority": _bound_ref("authorities/governing.json", b"governing"),
        "authenticated-promotion-authority": _bound_ref("authorities/promoted.json", b"promoted"),
    }
    start_values = {
        "adapter_binding": stage.adapter_binding,
        "admission_decision": materialized["confirmatory-admission"],
        "compiled_plan": stage.compiled_plan,
        "experiment_spec": stage.governing_spec,
        "execution_environment": stage.execution_environment,
        "grader": stage.grader,
        "grounding": stage.grounding,
        "health": stage.health,
        "promotion_authority": materialized["authenticated-promotion-authority"],
        "replay": stage.replay,
        "schedule": stage.schedule,
        "source_snapshot": stage.dataset_snapshot,
        "spec_authority": materialized["authenticated-spec-authority"],
    }
    run_start = RunStart(
        run_id="round6-exact-public-zero-network-run",
        experiment_id=registry.experiment_id,
        experiment_spec_sha256=registry.experiment_spec_sha256,
        execution_environment_sha256=registry.execution_environment_sha256,
        authenticated_spec_authority_sha256=registry.authenticated_spec_authority_sha256,
        promotion_authentication_sha256=registry.promotion_authentication_sha256,
        registry_start_sha256=registry.digest(),
        created_at="2026-07-14T12:00:02Z",
        expected_request_count=381,
        expected_request_set_sha256=expected_hash,
        authority_refs=tuple(
            NamedAuthorityRef(name=name, artifact=start_values[name])
            for name in _REQUIRED_START_AUTHORITIES
        ),
    )
    output = tmp_path / "output"
    output.mkdir()
    controller = SimpleNamespace(
        repository_root=tmp_path,
        workspace_root=tmp_path,
        expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
    )
    decision = SimpleNamespace(
        request=SimpleNamespace(
            purpose=AdmissionPurpose.CONFIRMATORY_EVALUATION,
            execution_mode=SimpleNamespace(value="production"),
        ),
        issued_at="2026-07-14T12:00:00Z",
        authorization_digest="c" * 64,
    )

    def parse_bound(_payload, _ref, _model, label):
        return {
            "compiled plan": SimpleNamespace(),
            "adapter binding": adapter,
            "execution environment": environment,
            "confirmatory request authority": request_authority,
        }[label]

    def assess(**kwargs):
        params = kwargs["params"]
        records = [
            {
                "person_id": params["person_a"],
                "vote_event_id": "us-house-118-2023-0001",
                "option": "yea",
                "congress": "118",
                "chamber": "house",
            },
            {
                "person_id": params["person_b"],
                "vote_event_id": "us-house-118-2023-0001",
                "option": "yea",
                "congress": "118",
                "chamber": "house",
            },
        ]
        return (
            CoverageAssessment(
                certificate_sha256="1" * 64,
                status=CoverageAssessmentStatus.COMPLETE,
                observed_tagged_union_count=2,
                observed_tagged_union_sha256="2" * 64,
                recomputation_evidence_sha256="3" * 64,
            ),
            records,
        )

    def backend(_model, **kwargs):
        renderer = _Exact381Renderer()
        turn = 0
        position = kwargs["provider_seed"] - 1

        async def sample(_prompt, _maximum):
            nonlocal turn
            code = 2_000_000 + position * 3 + turn if position < 21 else 1_000_000 + position
            turn += 1
            return ProviderSampleResponse(
                tokens=(code, 248046),
                stop_reason="stop",
                provider_seed=kwargs["provider_seed"],
                sampling_params_sha256="d" * 64,
                actual_model_identity=kwargs["effective_model_identity"],
                actual_adapter_path=kwargs["adapter_path"],
                adapter_binding_sha256=kwargs["adapter_binding_sha256"],
            )

        sample.provider_seed = kwargs["provider_seed"]
        sample.sampling_params_sha256 = "d" * 64
        return renderer, sample

    monkeypatch.setattr(
        "lab.qualification.round6_executor._reauthenticate_execution_authorities",
        lambda **_kwargs: (spec, b"spec", schedule_payload, governing, promotion),
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor._require_git_role_refs", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor._require_exact_admission_artifacts",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr("lab.qualification.round6_executor._parse_bound_model", parse_bound)
    monkeypatch.setattr(
        "lab.qualification.round6_executor.compile_request_envelopes",
        lambda *_a, **_k: envelopes,
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor.verify_round6_apparatus_smoke",
        lambda **_kwargs: smoke_audit,
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor._materialize_authority_model",
        lambda _output, *, label, authority: materialized[label],
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor.admitted_output_dir",
        lambda *_a, **_k: output,
    )
    monkeypatch.setattr(
        "lab.qualification.round6_executor.enforce_admission", lambda *_a, **_k: None
    )
    monkeypatch.setattr("lab.qualification.admission.enforce_admission", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "lab.qualification.admission.enforce_runtime_component_subset",
        lambda _controller, observed, **_kwargs: observed,
    )
    monkeypatch.setattr("lab.openmodel_driver._build_tinker_backend", backend)
    fixed_dt = datetime(2026, 7, 14, 12, 0, 3, tzinfo=UTC)
    monkeypatch.setattr("lab.openmodel_driver._utc_now", lambda: fixed_dt)
    monkeypatch.setattr(
        "lab.qualification.round6_executor._utc_now", lambda: "2026-07-14T12:00:03Z"
    )
    monkeypatch.setattr(
        "lab.qualification.round6_production_driver._utc_now",
        lambda: "2026-07-14T12:00:03Z",
    )
    monkeypatch.setattr(
        "lab.qualification.round6_production_driver._load_coverage",
        lambda **_kwargs: coverage,
    )
    monkeypatch.setattr(
        "lab.qualification.round6_production_driver.assess_pairwise_coverage", assess
    )
    monkeypatch.setattr("lab.qualification.replay.assess_pairwise_coverage", assess)

    from lab.qualification import round6_row_verification as row_verification

    monkeypatch.setattr(
        row_verification,
        "authenticate_experiment_authority",
        lambda *_a, **_k: (spec, b"spec", schedule_payload, governing),
    )
    monkeypatch.setattr(
        row_verification,
        "authenticate_promoted_runtime_authority",
        lambda *_a, **_k: promotion,
    )
    monkeypatch.setattr(
        row_verification, "compile_counterbalanced_schedule", lambda *_a, **_k: schedule
    )
    monkeypatch.setattr(row_verification, "_load_coverage_registry", lambda **_kwargs: coverage)
    monkeypatch.setattr(
        row_verification, "_offline_renderer", lambda *_a, **_k: _Exact381Renderer()
    )

    result = execute_round6_confirmatory(
        stage_artifacts=stage,
        role_manifest_payload=role_manifest_payload,
        request_authority_payload=request_payload,
        compiled_plan_payload=b"compiled-plan",
        adapter_binding_payload=b"adapter-binding",
        execution_environment_payload=b"environment",
        schedule_payload=schedule_payload,
        prompt_inventory_payload=prompt_payload,
        instance_inventory_payload=inventory_payload,
        dataset_snapshot_payload=snapshot_payload,
        smoke_source_closure=smoke_closure,
        governing_spec_commit_sha=governing.governing_spec_commit_sha,
        governing_spec_path=governing.governing_spec_path,
        promotion_commit_sha=promotion.promotion_commit_sha,
        promotion_authority_path=promotion.promotion_authority_path,
        promotion_verifier_receipt_path=promotion.verifier_receipt_path,
        registry_start=registry,
        run_start=run_start,
        admission_controller=controller,
        admission_decision=decision,
    )

    assert result.receipt.terminal_status == "success"
    assert result.receipt.persisted_row_count == 381
    assert result.graded_matrix is not None
    assert result.graded_matrix_artifact is not None
    assert len(result.graded_matrix.rows) == 381
    matrix_path = output / result.graded_matrix_artifact.uri
    assert matrix_path.read_bytes() == canonical_json_bytes(result.graded_matrix)
    assert sha256_bytes(matrix_path.read_bytes()) == result.graded_matrix_artifact.sha256
    assert result.graded_matrix.compute_digest() == result.graded_matrix.matrix_sha256
    assert result.graded_matrix_artifact.sha256 != result.graded_matrix.matrix_sha256
    assert (
        sum(isinstance(event.payload, OutcomeBoundEvent) for event in result.ledger.events) == 381
    )


def _minimal_execution(*, status: str, bundle=None) -> Round6ExecutionResult:
    return Round6ExecutionResult(
        journal_path=Path("journal.jsonl"),
        journal_checkpoint=SimpleNamespace(),  # type: ignore[arg-type]
        ledger=SimpleNamespace(),  # type: ignore[arg-type]
        registry=SimpleNamespace(),  # type: ignore[arg-type]
        receipt=SimpleNamespace(terminal_status=status),  # type: ignore[arg-type]
        artifact_bundle=bundle,
    )


def _minimal_matrix() -> CanonicalGradedMatrix:
    values = {
        "run_id": "run",
        "experiment_spec_sha256": "1" * 64,
        "execution_environment_sha256": "2" * 64,
        "registry_start_sha256": "3" * 64,
        "run_start_sha256": "4" * 64,
        "registry_sha256": "5" * 64,
        "ledger_sha256": "6" * 64,
        "terminal_event_sha256": "7" * 64,
        "execution_receipt_sha256": "8" * 64,
        "schedule_sha256": "9" * 64,
        "rows": (),
    }
    return CanonicalGradedMatrix.model_construct(
        **values,
        matrix_sha256=sha256_digest(values),
    )


@pytest.mark.parametrize("stage", ["smoke", "confirmatory"])
def test_stage_finalization_preserves_typed_aborted_incident(stage, tmp_path, monkeypatch):
    execution = _minimal_execution(status="aborted")
    if stage == "smoke":
        assert _aborted_execution_or_require_bundle(execution, stage=stage) is execution
        return

    verifier_called = False

    def unexpected_verifier(**_kwargs):
        nonlocal verifier_called
        verifier_called = True
        raise AssertionError("aborted trained-twin execution entered matrix verification")

    monkeypatch.setattr(
        "lab.qualification.round6_executor.verify_round6_confirmatory_rows",
        unexpected_verifier,
    )
    assert (
        _finalize_confirmatory_execution(
            execution,
            output_namespace=tmp_path,
            verification_arguments={},
        )
        is execution
    )
    assert verifier_called is False


@pytest.mark.parametrize("failure", ["tamper", "absence"])
def test_confirmatory_matrix_publication_rejects_tamper_or_absence(failure, tmp_path, monkeypatch):
    matrix = _minimal_matrix()
    execution = _minimal_execution(status="success", bundle=SimpleNamespace())
    monkeypatch.setattr(
        "lab.qualification.round6_executor.verify_round6_confirmatory_rows",
        lambda **_kwargs: matrix,
    )
    payload = canonical_json_bytes(matrix)
    target = tmp_path / "authorities" / f"canonical-graded-matrix-{sha256_bytes(payload)}.json"
    if failure == "tamper":
        target.parent.mkdir(parents=True)
        target.write_bytes(b"substituted")
    else:
        monkeypatch.setattr(
            "lab.qualification.round6_executor._atomic_write_bytes",
            lambda *_args, **_kwargs: None,
        )

    with pytest.raises(Round6ExecutorError, match="substituted|not durably published"):
        _finalize_confirmatory_execution(
            execution,
            output_namespace=tmp_path,
            verification_arguments={},
        )
