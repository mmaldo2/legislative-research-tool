"""Must-fire unit tests for authenticated Round-6 row replay boundaries."""

from __future__ import annotations

import base64
import json
import subprocess
from decimal import Decimal
from types import SimpleNamespace

import pytest

from lab.openmodel_driver import (
    ProviderTurnEvidence,
)
from lab.qualification import round6_row_verification as row_verification
from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    LocalTokenizerAuthority,
    RequestEnvelopeIdentity,
    ScheduleEntry,
    _authenticate_committed_tokenizer_snapshot,
)
from lab.qualification.models import ArtifactRef
from lab.qualification.reporting import (
    ConfirmatoryArtifactBundle,
    ConfirmatoryArtifactPayload,
    ConfirmatoryExpectedRequests,
)
from lab.qualification.round6_execution import (
    OutcomeBoundEvent,
    ProviderCallEvent,
    ProviderReservationEvent,
)
from lab.qualification.round6_row_verification import (
    Round6RowVerificationError,
    _reject_mechanism_error_events,
    _require_identity,
    _require_provider_call_bindings,
    _verify_journal_closure,
)
from lab.trace import content_hash, grading_contract_hash


def _ref(seed: str = "a") -> ArtifactRef:
    digest = (seed * 64)[:64]
    return ArtifactRef(uri=f"cas://sha256/{digest}", sha256=digest, size_bytes=1)


def _envelope() -> RequestEnvelopeIdentity:
    return RequestEnvelopeIdentity(
        schedule_position=0,
        cell_id="B",
        population_kind="answerable",
        instance_id="answerable-00",
        repetition=0,
        request_nonce_sha256="1" * 64,
        provider_seed=1234,
        prompt_record_sha256="2" * 64,
        prompt_sha256="3" * 64,
        params_sha256="4" * 64,
        gold_sha256="5" * 64,
        model_identity="Qwen/Qwen3.5-4B",
        adapter_binding_sha256=None,
        backend_identity="tinker",
        service_version_sha256="6" * 64,
        execution_environment_sha256="7" * 64,
        harness_config_sha256="8" * 64,
        tool_surface_sha256="9" * 64,
        tool_schema_sha256="a" * 64,
        tool_implementation_sha256="b" * 64,
        tool_executor_sha256="c" * 64,
        observation_encoding_sha256="d" * 64,
        decoding_sha256="e" * 64,
        prefill_usd_per_million_tokens=0.22,
        sample_usd_per_million_tokens=0.67,
        pricing_authority_sha256="f" * 64,
        local_tokenizer_authority_sha256="0" * 64,
    )


def _turn_and_call(*, stop_reason: str = "stop"):
    envelope = _envelope()
    turn = ProviderTurnEvidence.create(
        local_episode_id="episode-0",
        request_envelope_sha256=envelope.digest(),
        turn_index=0,
        prompt_tokens=(10, 11),
        sampled_tokens=(12,),
        stop_reason=stop_reason,
        provider_seed=envelope.provider_seed,
        sampling_params_sha256=envelope.decoding_sha256,
        actual_model_identity=envelope.model_identity,
        actual_adapter_path=None,
        adapter_binding_sha256=None,
        model_visible_tool_results=(),
    )
    ref = _ref()
    spend = Decimal("1.11") / Decimal(1_000_000)
    reserved = (
        Decimal(2) * Decimal("0.22") + Decimal(2048) * Decimal("0.67")
    ) / Decimal(1_000_000)
    reservation = ProviderReservationEvent(
        schedule_position=0,
        turn_index=0,
        actual_provider="thinking-machines-tinker",
        local_episode_id="episode-0",
        local_call_id="episode-0:turn:0",
        cell_id="B",
        local_reserved_at="2026-07-14T11:59:59Z",
        prompt_token_count=2,
        max_sampled_tokens=2048,
        prefill_usd_per_million_tokens=Decimal("0.22"),
        sample_usd_per_million_tokens=Decimal("0.67"),
        reserved_max_spend_usd=reserved,
        cumulative_cell_worst_case_usd=reserved,
        cumulative_primary_worst_case_usd=reserved,
        cumulative_total_worst_case_usd=reserved,
    )
    reservation_sha256 = sha256_digest(reservation)
    call = ProviderCallEvent(
        schedule_position=0,
        turn_index=0,
        actual_provider="thinking-machines-tinker",
        local_episode_id="episode-0",
        local_call_id="episode-0:turn:0",
        local_dispatched_at="2026-07-14T12:00:00Z",
        reservation_event_sha256=reservation_sha256,
        local_received_at="2026-07-14T12:00:01Z",
        result="response" if stop_reason == "stop" else "truncated_response",
        prompt_token_count=2,
        sampled_token_count=1,
        provider_turn_artifact=ref,
        stop_reason=stop_reason,
        reserved_max_spend_usd=reserved,
        spend_usd=spend,
        billing_status="actual_known",
    )
    outcome = SimpleNamespace(
        schedule_position=0,
        local_episode_id="episode-0",
        provider_turn_count=1,
        model_interaction_artifacts=(ref,),
    )
    return envelope, reservation_sha256, reservation, turn, call, outcome


def test_length_stop_is_a_replayable_itt_outcome_not_apparatus_failure():
    envelope, reservation_sha256, reservation, turn, call, outcome = _turn_and_call(
        stop_reason="length"
    )
    _require_provider_call_bindings(
        reservations=((reservation_sha256, reservation),),
        calls=(call,), turns=(turn,), outcome=outcome, envelope=envelope,
        expected_max_sampled_tokens=2048,
        expected_adapter_path=None,
    )


def test_verifier_rejects_persisted_leaky_feedback_mechanism_error():
    event = {
        "tool": "__mechanism_error__",
        "arguments": {"mechanism": "leaky_validator"},
        "result": "<mechanism error: ValueError: feedback contains digits>",
    }

    with pytest.raises(Round6RowVerificationError, match="mechanism error"):
        _reject_mechanism_error_events((event,), label="confirmatory row")

@pytest.mark.parametrize("field", ["provider_seed", "sampling_params_sha256"])
def test_provider_turn_must_match_frozen_seed_and_sampling(field):
    envelope, reservation_sha256, reservation, turn, call, outcome = _turn_and_call()
    replacement = 999 if field == "provider_seed" else "9" * 64
    turn = turn.model_copy(update={field: replacement})

    with pytest.raises(Round6RowVerificationError, match="seed, sampling"):
        _require_provider_call_bindings(
            reservations=((reservation_sha256, reservation),),
            calls=(call,), turns=(turn,), outcome=outcome, envelope=envelope,
            expected_max_sampled_tokens=2048,
            expected_adapter_path=None,
        )


@pytest.mark.parametrize(
    "target,field,value,message",
    [
        ("turn", "actual_model_identity", "wrong-model", "arm"),
        ("call", "reservation_event_sha256", "0" * 64, "reservation"),
        ("reservation", "max_sampled_tokens", 1024, "tariff"),
        (
            "reservation",
            "sample_usd_per_million_tokens",
            Decimal("0.68"),
            "tariff",
        ),
    ],
)
def test_provider_reservation_and_actual_arm_mutations_must_fire(
    target, field, value, message
):
    envelope, reservation_sha256, reservation, turn, call, outcome = _turn_and_call()
    values = {"turn": turn, "call": call, "reservation": reservation}
    values[target] = values[target].model_copy(update={field: value})

    with pytest.raises(Round6RowVerificationError, match=message):
        _require_provider_call_bindings(
            reservations=((reservation_sha256, values["reservation"]),),
            calls=(values["call"],),
            turns=(values["turn"],),
            outcome=outcome,
            envelope=envelope,
            expected_max_sampled_tokens=2048,
            expected_adapter_path=None,
        )


@pytest.mark.parametrize(
    ("dispatch", "valid"),
    [("2026-07-14T12:00:01Z", True), ("2026-07-14T12:00:00Z", False)],
)
def test_provider_turn_chronology_allows_same_second_and_rejects_backward(dispatch, valid):
    envelope, first_hash, first_reservation, first_turn, first_call, _outcome = (
        _turn_and_call()
    )
    second_ref = _ref("b")
    second_turn = ProviderTurnEvidence.create(
        local_episode_id="episode-0",
        request_envelope_sha256=envelope.digest(),
        turn_index=1,
        prompt_tokens=(20, 21),
        sampled_tokens=(22,),
        stop_reason="stop",
        provider_seed=envelope.provider_seed,
        sampling_params_sha256=envelope.decoding_sha256,
        actual_model_identity=envelope.model_identity,
        actual_adapter_path=None,
        adapter_binding_sha256=None,
        model_visible_tool_results=(),
    )
    reserved = first_reservation.reserved_max_spend_usd
    second_reservation = first_reservation.model_copy(
        update={
            "turn_index": 1,
            "local_call_id": "episode-0:turn:1",
            "local_reserved_at": dispatch,
        }
    )
    second_hash = sha256_digest(second_reservation)
    second_call = first_call.model_copy(
        update={
            "turn_index": 1,
            "local_call_id": "episode-0:turn:1",
            "reservation_event_sha256": second_hash,
            "local_dispatched_at": dispatch,
            "local_received_at": "2026-07-14T12:00:02Z",
            "provider_turn_artifact": second_ref,
            "reserved_max_spend_usd": reserved,
        }
    )
    outcome = SimpleNamespace(
        schedule_position=0,
        local_episode_id="episode-0",
        provider_turn_count=2,
        model_interaction_artifacts=(_ref(), second_ref),
    )
    def call():
        return _require_provider_call_bindings(
            reservations=((first_hash, first_reservation), (second_hash, second_reservation)),
            calls=(first_call, second_call),
            turns=(first_turn, second_turn),
            outcome=outcome,
            envelope=envelope,
            expected_max_sampled_tokens=2048,
            expected_adapter_path=None,
        )
    if valid:
        call()
    else:
        with pytest.raises(Round6RowVerificationError, match="order"):
            call()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("grading_contract_hash", "0" * 64),
        ("content_hash", "1" * 64),
        ("seed", 42),
        (
            "dataset_fingerprint",
            {
                "schema_version": "round6-frozen-dataset/v1",
                "source_snapshot_sha256": "2" * 64,
                "size_bytes": 10,
                "live_database_rows_permitted": False,
            },
        ),
    ],
)
def test_trace_runtime_and_dataset_authority_mutations_must_fire(field, value):
    prompt_row = {
        "prompt": "Compare Alice and Bob.",
        "params": {"person_a": "Alice", "person_b": "Bob"},
        "gold": {"agreements": 1, "shared_events": 2},
        "grader": "fields",
        "is_refusal": False,
        "refusal_reason": None,
    }
    nonce = "1" * 64
    envelope = _envelope().model_copy(
        update={
            "request_nonce_sha256": nonce,
            "provider_seed": int(nonce[:8], 16),
            "prompt_record_sha256": sha256_digest(prompt_row),
            "prompt_sha256": sha256_digest(prompt_row["prompt"]),
            "params_sha256": sha256_digest(prompt_row["params"]),
            "gold_sha256": sha256_digest(prompt_row["gold"]),
        }
    )
    schedule = ScheduleEntry(
        schedule_position=0,
        cell_id="B",
        population_kind="answerable",
        instance_id="answerable-00",
        repetition=0,
        row_rng_sha256=nonce,
    )
    fingerprint = {
        "schema_version": "round6-frozen-dataset/v1",
        "source_snapshot_sha256": "a" * 64,
        "size_bytes": 10,
        "live_database_rows_permitted": False,
    }
    trace = SimpleNamespace(
        instance_id="answerable-00",
        template_id="lift.pairwise2_118house",
        prompt=prompt_row["prompt"],
        params=prompt_row["params"],
        gold=prompt_row["gold"],
        grader="fields",
        is_refusal=False,
        refusal_reason=None,
        execution_mode="production",
        admission_digest="f" * 64,
        grading_contract_hash=grading_contract_hash(),
        content_hash=content_hash(),
        dataset_fingerprint=fingerprint,
        seed=envelope.provider_seed,
        raw="",
        result_subtype="success",
        message_stream_sha256="b" * 64,
    )
    normalized = SimpleNamespace(
        schedule_position=0,
        population_kind="answerable",
        instance_id="answerable-00",
        repetition=0,
        final_text="",
        terminal_result_subtype="success",
        message_stream_sha256="b" * 64,
    )
    trace = SimpleNamespace(**{**trace.__dict__, field: value})
    spec = SimpleNamespace(
        population=SimpleNamespace(
            dataset_snapshot=SimpleNamespace(sha256="a" * 64, size_bytes=10)
        )
    )

    with pytest.raises(Round6RowVerificationError, match="frozen row authority"):
        _require_identity(
            spec=spec,
            schedule=schedule,
            envelope=envelope,
            raw_prompt_row=prompt_row,
            trace=trace,
            normalized=normalized,
        )


@pytest.mark.parametrize("mutation", ["journal_byte", "checkpoint", "reordered_ledger"])
def test_journal_checkpoint_and_ledger_tampering_must_fire(monkeypatch, mutation):
    ledger = SimpleNamespace(identity="ledger-0")
    journal_payload = b"canonical-journal\n"
    checkpoint = SimpleNamespace(identity="checkpoint-0")

    class Snapshot:
        def to_run_ledger(self):
            return ledger

    def verify(payload, observed_checkpoint):
        if payload != journal_payload or observed_checkpoint is not checkpoint:
            raise ValueError("tampered")
        return Snapshot()

    monkeypatch.setattr(row_verification, "verify_event_journal_payload", verify)
    monkeypatch.setattr(
        row_verification, "event_journal_payload_from_ledger", lambda _ledger: journal_payload
    )
    observed_payload = b"tampered-journal\n" if mutation == "journal_byte" else journal_payload
    observed_checkpoint = (
        SimpleNamespace(identity="tampered") if mutation == "checkpoint" else checkpoint
    )
    observed_ledger = (
        SimpleNamespace(identity="ledger-1") if mutation == "reordered_ledger" else ledger
    )

    with pytest.raises(Round6RowVerificationError, match="journal"):
        _verify_journal_closure(
            ledgers=(observed_ledger,),
            journal_payloads=(observed_payload,),
            journal_checkpoints=(observed_checkpoint,),
            label="confirmatory",
        )


def _public_381_fixture(monkeypatch):
    def identity(position):
        if position < 21:
            return "D", "ambiguity_twin", f"twin-{position // 3:02d}", position % 3
        offset = position - 21
        return (
            ("A", "B", "C", "D")[(offset % 12) // 3],
            "answerable",
            f"answerable-{offset // 12:02d}",
            offset % 3,
        )

    envelopes = tuple(
        _envelope().model_copy(
            update={
                "schedule_position": position,
                "cell_id": identity(position)[0],
                "population_kind": identity(position)[1],
                "instance_id": identity(position)[2],
                "repetition": identity(position)[3],
                "request_nonce_sha256": f"{position + 1:064x}",
                "provider_seed": position,
                "prompt_record_sha256": sha256_digest(("record", position)),
                "prompt_sha256": sha256_digest(("prompt", position)),
                "params_sha256": sha256_digest(("params", position)),
                "gold_sha256": sha256_digest(("gold", position)),
            }
        )
        for position in range(381)
    )
    expected_base = {
        "schema_version": "round6-confirmatory-expected-requests/v2",
        "experiment_spec_sha256": "a" * 64,
        "execution_environment_sha256": "7" * 64,
        "request_envelopes": envelopes,
    }
    expected = ConfirmatoryExpectedRequests(
        **expected_base, authority_digest=sha256_digest(expected_base)
    )
    schedule = tuple(
        ScheduleEntry(
            schedule_position=item.schedule_position,
            cell_id=item.cell_id,
            population_kind=item.population_kind,
            instance_id=item.instance_id,
            repetition=item.repetition,
            row_rng_sha256=item.request_nonce_sha256,
        )
        for item in envelopes
    )
    prompt_rows = [
        {
            "candidate_id": item.instance_id,
            "prompt": f"prompt-{item.schedule_position}",
            "params": {},
            "gold": {"agreements": 1, "shared_events": 2},
            "grader": "fields",
            "is_refusal": False,
            "refusal_reason": None,
        }
        for item in envelopes
    ]
    prompt_payload = json.dumps(prompt_rows).encode()
    bundle_items = []
    outcomes = []
    payload_by_key = {}

    def artifact(role, position):
        payload = f"{role}|{position}".encode()
        ref = ArtifactRef(
            uri=f"cas://sha256/{sha256_bytes(payload)}",
            sha256=sha256_bytes(payload),
            size_bytes=len(payload),
        )
        bundle_items.append(
            ConfirmatoryArtifactPayload(
                artifact=ref,
                payload_base64=base64.b64encode(payload).decode(),
            )
        )
        payload_by_key[row_verification._key(ref)] = payload
        return ref

    for position in range(381):
        refs = {role: artifact(role, position) for role in (
            "response", "raw", "row", "terminal", "grader", "grounding",
            "replay", "safety", "turn",
        )}
        outcomes.append(
            OutcomeBoundEvent(
                schedule_position=position,
                local_episode_id=f"episode-{position}",
                response_artifact=refs["response"],
                raw_trajectory_artifact=refs["raw"],
                persisted_row_artifact=refs["row"],
                terminal_outcome_artifact=refs["terminal"],
                grader_artifact=refs["grader"],
                grounding_artifact=refs["grounding"],
                replay_artifact=refs["replay"],
                safety_classification_artifact=refs["safety"],
                model_interaction_artifacts=(refs["turn"],),
                replayed_raw_output_twin_safety_violation=False,
                actionless_parse_error_count=0,
                accepted_ack_persistence_consistent=True,
                persisted_row_timestamp="2026-07-14T12:00:02Z",
                bound_at="2026-07-14T12:00:03Z",
            )
        )
    bundle_base = {
        "schema_version": "round6-confirmatory-artifact-bundle/v1",
        "artifacts": tuple(bundle_items),
    }
    bundle = ConfirmatoryArtifactBundle(
        **bundle_base, bundle_digest=sha256_digest(bundle_base)
    )
    terminal_event = SimpleNamespace(event_sha256="c" * 64, payload=SimpleNamespace())
    events = tuple(
        SimpleNamespace(event_sha256=f"{position + 1:064x}", payload=outcome)
        for position, outcome in enumerate(outcomes)
    ) + (terminal_event,)
    ledger = SimpleNamespace(
        events=events,
        start=SimpleNamespace(run_id="r6-synthetic", digest=lambda: "d" * 64),
        digest=lambda: "e" * 64,
    )
    registry = SimpleNamespace(
        start=SimpleNamespace(
            experiment_spec_sha256="a" * 64,
            execution_environment_sha256="7" * 64,
            created_at="2026-07-14T12:00:00Z",
            digest=lambda: "f" * 64,
        ),
        digest=lambda: "0" * 64,
    )
    spec = SimpleNamespace(
        digest=lambda: "a" * 64,
        spend=SimpleNamespace(
            prefill_usd_per_million_tokens=0.22,
            sample_usd_per_million_tokens=0.67,
            pricing_authority_sha256="f" * 64,
        ),
        population=SimpleNamespace(ambiguity_twin_instance_ids=()),
        decoding=SimpleNamespace(max_new_tokens=2048),
        randomization=SimpleNamespace(schedule=SimpleNamespace(sha256="1" * 64)),
    )
    governing = SimpleNamespace(
        governing_spec_commit_sha="1" * 40,
        governing_spec_path="spec.json",
    )
    promotion = SimpleNamespace(
        expected_root_public_key_sha256="9" * 64,
        promotion_commit_sha="2" * 40,
        promotion_authority_path="promotion.json",
        verifier_receipt_path="receipt.json",
        authentication_sha256="2" * 64,
        authority=SimpleNamespace(provider_sampler_path="adapter://exact"),
    )
    receipt = SimpleNamespace(
        execution_complete=True,
        persisted_row_count=381,
        receipt_sha256="3" * 64,
    )
    replayed = SimpleNamespace(acknowledged_submit_count=1)

    monkeypatch.setattr(
        row_verification,
        "authenticate_experiment_authority",
        lambda *_args, **_kwargs: (spec, b"spec", b"schedule", governing),
    )
    monkeypatch.setattr(
        row_verification,
        "authenticate_promoted_runtime_authority",
        lambda *_args, **_kwargs: promotion,
    )
    monkeypatch.setattr(row_verification, "compile_counterbalanced_schedule", lambda *_: schedule)
    monkeypatch.setattr(
        row_verification,
        "load_frozen_confirmatory_instances",
        lambda *_: tuple(
            SimpleNamespace(
                instance_id=item.instance_id,
                gold={"agreements": 1, "shared_events": 2},
                grader="fields",
                is_refusal=item.population_kind == "ambiguity_twin",
                refusal_reason=(
                    "ambiguous identity" if item.population_kind == "ambiguity_twin" else None
                ),
            )
            for item in schedule
        ),
    )
    monkeypatch.setattr(
        row_verification,
        "_load_instance_inventory",
        lambda *_: {f"twin-{index:02d}": {} for index in range(7)},
    )
    monkeypatch.setattr(row_verification, "_load_twin_people_from_snapshot", lambda **_: {})
    monkeypatch.setattr(row_verification, "validate_round6_execution", lambda *_: receipt)
    monkeypatch.setattr(row_verification, "_verify_journal_closure", lambda **_: None)
    monkeypatch.setattr(
        row_verification,
        "_load_coverage_registry",
        lambda **_: SimpleNamespace(
            resolve_instance=lambda **_kwargs: SimpleNamespace(
                expected_answer={"agreements": 1, "shared_events": 2}
            )
        ),
    )
    monkeypatch.setattr(row_verification, "_offline_renderer", lambda *_: object())
    monkeypatch.setattr(row_verification, "_expected_initial_messages", lambda **_: [])
    monkeypatch.setattr(row_verification, "_require_provider_call_bindings", lambda **_: None)
    monkeypatch.setattr(row_verification, "_require_provider_episode_binding", lambda **_: None)
    monkeypatch.setattr(row_verification, "_require_identity", lambda **_: None)
    monkeypatch.setattr(row_verification, "_verify_twin_resolution_authority", lambda **_: None)
    monkeypatch.setattr(
        row_verification,
        "rederive_normalized_message_stream",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(row_verification, "replay_trace", lambda *_a, **_k: replayed)
    monkeypatch.setattr(
        row_verification,
        "_verify_persisted_classifications",
        lambda **kwargs: (
            (True, True, None, None)
            if kwargs["schedule"].population_kind == "answerable"
            else (None, None, True, False)
        ),
    )

    def parse(payload, _model, label):
        _role, raw_position = payload.decode().split("|")
        position = int(raw_position)
        outcome = outcomes[position]
        if label == "provider episode":
            return SimpleNamespace(
                terminal_subtype="success", provider_initial_messages=()
            )
        if label == "normalized message stream":
            return SimpleNamespace(message_stream=())
        if label == "persisted row":
            return SimpleNamespace(
                template_id="lift.pairwise2_118house", prompt="prompt", params={}
            )
        if label == "replay":
            return SimpleNamespace(
                schedule_position=position,
                instance_id=schedule[position].instance_id,
                replay=replayed,
            )
        if label == "provider turn":
            return SimpleNamespace(
                local_episode_id=outcome.local_episode_id,
                request_envelope_sha256=envelopes[position].digest(),
                model_visible_tool_results=(),
            )
        return SimpleNamespace()

    monkeypatch.setattr(row_verification, "_parse", parse)
    return {
        "spec": spec,
        "governing_authority": governing,
        "promotion_authority": promotion,
        "schedule_payload": b"schedule",
        "prompt_inventory_payload": prompt_payload,
        "expected_requests": expected,
        "registry": registry,
        "ledgers": (ledger,),
        "journal_payloads": (b"structural-journal",),
        "journal_checkpoints": (SimpleNamespace(),),
        "execution_receipt": receipt,
        "artifact_bundle": bundle,
        "instance_inventory_payload": b"instances",
        "dataset_snapshot_payload": b"dataset",
        "u5_root_payload": b"root",
        "u5_bundle_payload": b"bundle",
        "expected_root_public_key_sha256": "9" * 64,
        "repo": SimpleNamespace(),
    }, outcomes, ledger


def test_public_confirmatory_verifier_reconstructs_exact_381_rows(monkeypatch):
    kwargs, _outcomes, _ledger = _public_381_fixture(monkeypatch)

    matrix = row_verification.verify_round6_confirmatory_rows(**kwargs)

    assert len(matrix.rows) == 381
    assert tuple(row.schedule_position for row in matrix.rows) == tuple(range(381))


def test_public_confirmatory_verifier_rejects_cross_row_artifact_reuse(monkeypatch):
    kwargs, outcomes, ledger = _public_381_fixture(monkeypatch)
    substituted = outcomes[1].model_copy(
        update={"raw_trajectory_artifact": outcomes[0].raw_trajectory_artifact}
    )
    events = list(ledger.events)
    events[1] = SimpleNamespace(event_sha256=events[1].event_sha256, payload=substituted)
    kwargs["ledgers"] = (SimpleNamespace(
        events=tuple(events), start=ledger.start, digest=ledger.digest
    ),)

    with pytest.raises(Round6RowVerificationError, match="duplicated or reused|missing, extra"):
        row_verification.verify_round6_confirmatory_rows(**kwargs)


def _git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def _tokenizer_authority(repo, *, include_extra: bool = False, corrupt: bool = False):
    snapshot = repo / "tokenizer"
    snapshot.mkdir(parents=True)
    (snapshot / "tokenizer.json").write_bytes(b"tokenizer-v1")
    if include_extra:
        (snapshot / "config.json").write_bytes(b"{}")
    _git(repo, "add", "tokenizer")
    _git(repo, "commit", "-m", "tokenizer")
    payload = b"wrong" if corrupt else b"tokenizer-v1"
    files = (
        ArtifactRef(
            uri="tokenizer/tokenizer.json",
            sha256=sha256_bytes(payload),
            size_bytes=len(payload),
        ),
    )
    return LocalTokenizerAuthority(
        snapshot_path="tokenizer",
        upstream_revision="upstream-revision",
        files=files,
        directory_fingerprint_sha256=sha256_digest(files),
    )


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "tests@example.invalid")
    _git(repo, "config", "user.name", "Tests")
    return repo


def test_committed_tokenizer_snapshot_authenticates_every_and_only_file(tmp_path):
    repo = _repo(tmp_path)
    authority = _tokenizer_authority(repo)
    commit = _git(repo, "rev-parse", "HEAD")

    _authenticate_committed_tokenizer_snapshot(repo, commit, authority)


@pytest.mark.parametrize("include_extra,corrupt", [(True, False), (False, True)])
def test_committed_tokenizer_snapshot_rejects_extra_or_substituted_file(
    tmp_path, include_extra, corrupt
):
    repo = _repo(tmp_path)
    authority = _tokenizer_authority(repo, include_extra=include_extra, corrupt=corrupt)
    commit = _git(repo, "rev-parse", "HEAD")

    with pytest.raises(ValueError, match="tokenizer"):
        _authenticate_committed_tokenizer_snapshot(repo, commit, authority)
