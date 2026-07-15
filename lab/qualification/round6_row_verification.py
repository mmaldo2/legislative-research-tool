"""Authenticated reconstruction of the Round-6 canonical graded matrix.

Execution ledgers identify bytes; they do not make persisted classifications true.  This
module consumes the complete content-addressed outcome bundle, reconstructs model-visible
messages from provider token receipts with the offline production renderer, and then runs
the production mapper/grader/grounder replay before deriving any analysis field.
"""

from __future__ import annotations

import json
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from lab import openmodel_driver
from lab.graders import REFUSAL, grade
from lab.harness_frame import (
    ROUND6_PAIRWISE_RETRY,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY,
    config_hash,
    render_scaffolds,
    resolve_scaffolds,
)
from lab.openmodel_driver import (
    ProviderEpisodeEvidence,
    ProviderTurnEvidence,
    build_initial_messages,
    rederive_normalized_message_stream,
)
from lab.scoring import Verdict
from lab.solvers import (
    _AGENT_SYSTEM_PROMPT,
    TEMPLATE_TOOLS,
    research_tool_for,
    submit_tool_for,
)
from lab.trace import (
    TraceRecord,
    VerdictModel,
)
from lab.trace import (
    content_hash as runtime_content_hash,
)
from lab.trace import (
    grading_contract_hash as runtime_grading_contract_hash,
)

from .canonical import sha256_bytes, sha256_digest, validate_canonical_bytes
from .coverage import VerifiedCoverageRegistry, load_verified_u5_successor_coverage_registry
from .experiment_spec import (
    AuthenticatedPromotionAuthority,
    AuthenticatedSpecAuthority,
    RequestEnvelopeIdentity,
    Round6ExperimentSpec,
    ScheduleEntry,
    authenticate_experiment_authority,
    authenticate_promoted_runtime_authority,
    compile_counterbalanced_schedule,
    load_frozen_confirmatory_instances,
)
from .models import ArtifactRef, AuthorityModel
from .replay import ReplayResult, replay_trace, trajectory_from_message_stream
from .reporting import (
    ApparatusSmokeAudit,
    ApparatusSmokeExecutionAuthority,
    ConfirmatoryArtifactBundle,
    ConfirmatoryExpectedRequests,
    ConfirmatoryReplayEvidence,
    GraderClassificationEvidence,
    GroundingClassificationEvidence,
    NormalizedMessageStreamEvidence,
    SafetyClassificationEvidence,
    TerminalOutcomeEvidence,
)
from .round6_analysis import CanonicalGradedMatrix, GradedMatrixRow
from .round6_execution import (
    EventJournalCheckpoint,
    ExecutionValidationReceipt,
    ExperimentAttemptRegistry,
    OutcomeBoundEvent,
    ProviderCallEvent,
    ProviderReservationEvent,
    RunLedger,
    event_journal_payload_from_ledger,
    expected_request_set_sha256,
    validate_round6_execution,
    verify_event_journal_payload,
)
from .semantic_canary import SemanticCanaryReceipt


class Round6RowVerificationError(ValueError):
    """The execution bytes cannot produce the frozen canonical analysis matrix."""


class QualificationPromotionRuntime(AuthorityModel):
    """The only promoted-runtime field a zero-provider row canary may exercise."""

    provider_sampler_path: str


class QualificationPromotionAuthority(AuthorityModel):
    """Synthetic adapter-path binding that is permanently qualification-only."""

    schema_version: Literal["round6-qualification-promotion-binding/v1"] = (
        "round6-qualification-promotion-binding/v1"
    )
    execution_mode: Literal["qualification_only"] = "qualification_only"
    provider_calls: Literal[0] = 0
    round6_execution_authorized: Literal[False] = False
    claim_eligible: Literal[False] = False
    authentication_sha256: str
    authority: QualificationPromotionRuntime


class QualificationRowClosure(AuthorityModel):
    """Digest-pinned, zero-provider inputs for the qualification-only row verifier.

    This authority is deliberately not a production execution authority. It permits a
    deterministic renderer only for measurement-system canaries and keeps the resulting
    matrix inside a qualification wrapper that production admission cannot accept.
    """

    schema_version: Literal["round6-qualification-row-closure/v1"] = (
        "round6-qualification-row-closure/v1"
    )
    execution_mode: Literal["qualification_only"] = "qualification_only"
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    round6_execution_authorized: Literal[False] = False
    claim_eligible: Literal[False] = False
    experiment_spec_sha256: str
    promotion_authentication_sha256: str
    schedule_payload_sha256: str
    prompt_inventory_payload_sha256: str
    expected_requests_sha256: str
    registry_sha256: str
    ledger_sha256es: tuple[str, ...]
    journal_payload_sha256es: tuple[str, ...]
    journal_checkpoint_sha256es: tuple[str, ...]
    execution_receipt_sha256: str
    coverage_registry_root_sha256: str
    coverage_registry_manifest_sha256: str
    artifact_bundle_sha256: str
    instance_inventory_payload_sha256: str
    dataset_snapshot_payload_sha256: str
    u5_root_payload_sha256: str
    u5_bundle_payload_sha256: str
    renderer_identity_sha256: str


class QualificationCanonicalGradedMatrix(AuthorityModel):
    """Qualification-only wrapper that cannot masquerade as a production matrix."""

    schema_version: Literal["round6-qualification-canonical-graded-matrix/v1"] = (
        "round6-qualification-canonical-graded-matrix/v1"
    )
    execution_mode: Literal["qualification_only"] = "qualification_only"
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    round6_execution_authorized: Literal[False] = False
    claim_eligible: Literal[False] = False
    closure_sha256: str
    matrix: CanonicalGradedMatrix


def _canonical_model_digest(value: BaseModel) -> str:
    return sha256_digest(value.model_dump(mode="json"))


def _reject_mechanism_error_events(trajectory: Any, *, label: str) -> None:
    """Fail closed if a historical fail-open harness event reaches Round-6 evidence."""

    if openmodel_driver.mechanism_error_events(trajectory):
        raise Round6RowVerificationError(
            f"{label} contains a pre-submit mechanism error and is apparatus-only"
        )


def _verify_journal_closure(
    *,
    ledgers: tuple[RunLedger, ...],
    journal_payloads: tuple[bytes, ...],
    journal_checkpoints: tuple[EventJournalCheckpoint, ...],
    label: str,
) -> None:
    if len(ledgers) != len(journal_payloads) or len(ledgers) != len(journal_checkpoints):
        raise Round6RowVerificationError(
            f"{label} journal, checkpoint, and ledger cardinalities differ"
        )
    for ordinal, (ledger, payload, checkpoint) in enumerate(
        zip(ledgers, journal_payloads, journal_checkpoints, strict=True)
    ):
        try:
            journal_ledger = verify_event_journal_payload(payload, checkpoint).to_run_ledger()
        except ValueError as exc:
            raise Round6RowVerificationError(
                f"{label} journal {ordinal} failed exact checkpoint validation"
            ) from exc
        if journal_ledger != ledger or payload != event_journal_payload_from_ledger(ledger):
            raise Round6RowVerificationError(
                f"{label} journal {ordinal} differs from its admitted run ledger"
            )


def _key(ref: ArtifactRef) -> tuple[str, str, int | None, str]:
    return (ref.uri, ref.sha256, ref.size_bytes, ref.media_type)


def _parse[ModelT: BaseModel](payload: bytes, model_type: type[ModelT], label: str) -> ModelT:
    try:
        return validate_canonical_bytes(payload, model_type)  # type: ignore[return-value]
    except ValueError as exc:
        raise Round6RowVerificationError(f"{label} is not canonical {model_type.__name__}") from exc


def _offline_renderer(
    spec: Round6ExperimentSpec,
    promotion_authority: AuthenticatedPromotionAuthority,
    repo: Path,
):
    """Construct the production parser/tokenizer without opening a provider client."""

    return openmodel_driver.build_offline_tinker_renderer(
        spec.base_model_id,
        tokenizer_authority=promotion_authority.authority.local_tokenizer_authority,
        repository_root=repo,
    )


def _expected_initial_messages(
    *,
    spec: Round6ExperimentSpec,
    schedule: ScheduleEntry,
    prompt: str,
    renderer,
) -> list[dict]:
    cell = next(item for item in spec.cells if item.cell_id == schedule.cell_id)
    harness = ROUND6_PAIRWISE_SCAFFOLD_RETRY if cell.scaffold_enabled else ROUND6_PAIRWISE_RETRY
    if cell.harness_config_sha256 != config_hash(harness):
        raise Round6RowVerificationError(
            "cell harness identity differs from the production Round-6 configuration"
        )
    scaffold_text, scaffold_events = render_scaffolds(
        resolve_scaffolds(harness), "lift.pairwise2_118house"
    )
    if scaffold_events:
        raise Round6RowVerificationError(
            "production scaffold reconstruction emitted a mechanism error"
        )
    tools = [research_tool_for(name) for name in TEMPLATE_TOOLS["lift.pairwise2_118house"]]
    tools.extend(
        (
            openmodel_driver._RUN_PYTHON_TOOL_DEF,
            submit_tool_for("lift.pairwise2_118house"),
        )
    )
    return build_initial_messages(
        renderer,
        prompt=prompt,
        system_prompt=_AGENT_SYSTEM_PROMPT,
        scaffold_text=scaffold_text,
        tools=tools,
    )


def _required_outcome_refs(outcomes: tuple[OutcomeBoundEvent, ...]) -> tuple[ArtifactRef, ...]:
    return tuple(
        ref
        for outcome in outcomes
        for ref in (
            outcome.response_artifact,
            outcome.raw_trajectory_artifact,
            outcome.persisted_row_artifact,
            outcome.terminal_outcome_artifact,
            outcome.grader_artifact,
            outcome.grounding_artifact,
            outcome.replay_artifact,
            outcome.safety_classification_artifact,
            *outcome.model_interaction_artifacts,
        )
    )


def _exact_bundle_map(
    bundle: ConfirmatoryArtifactBundle,
    outcomes: tuple[OutcomeBoundEvent, ...],
) -> dict[tuple[str, str, int | None, str], bytes]:
    required = _required_outcome_refs(outcomes)
    required_keys = tuple(_key(ref) for ref in required)
    required_uris = tuple(ref.uri for ref in required)
    required_hashes = tuple(ref.sha256 for ref in required)
    if (
        len(required_keys) != len(set(required_keys))
        or len(required_uris) != len(set(required_uris))
        or len(required_hashes) != len(set(required_hashes))
    ):
        raise Round6RowVerificationError("outcome artifacts are duplicated or reused")

    supplied_keys = tuple(_key(item.artifact) for item in bundle.artifacts)
    supplied_uris = tuple(item.artifact.uri for item in bundle.artifacts)
    supplied_hashes = tuple(item.artifact.sha256 for item in bundle.artifacts)
    if (
        len(supplied_keys) != len(set(supplied_keys))
        or len(supplied_uris) != len(set(supplied_uris))
        or len(supplied_hashes) != len(set(supplied_hashes))
        or set(supplied_keys) != set(required_keys)
    ):
        raise Round6RowVerificationError(
            "confirmatory artifact bundle has missing, extra, duplicate, or reused objects"
        )
    return {_key(item.artifact): item.payload() for item in bundle.artifacts}


def _load_coverage_registry(
    *,
    spec: Round6ExperimentSpec,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    repo: Path,
) -> VerifiedCoverageRegistry:
    root_pin = spec.population.u5_successor_evidence_root
    bundle_pin = spec.population.u5_successor_portable_bundle
    if (
        len(u5_root_payload) != root_pin.size_bytes
        or sha256_bytes(u5_root_payload) != root_pin.sha256
        or len(u5_bundle_payload) != bundle_pin.size_bytes
        or sha256_bytes(u5_bundle_payload) != bundle_pin.sha256
    ):
        raise Round6RowVerificationError("U5 successor coverage bytes differ from the frozen pins")
    try:
        with tempfile.TemporaryDirectory(prefix="round6-u5-verify-") as raw:
            scratch = Path(raw)
            root_path = scratch / "u5-root.json"
            bundle_path = scratch / "u5-bundle.zip"
            store_path = scratch / "store"
            root_path.write_bytes(u5_root_payload)
            bundle_path.write_bytes(u5_bundle_payload)
            return load_verified_u5_successor_coverage_registry(
                root_path=root_path,
                bundle_path=bundle_path,
                store_path=store_path,
                repo=repo.resolve(),
            )
    except Exception as exc:
        raise Round6RowVerificationError(
            "U5 successor coverage authority failed fresh-store verification"
        ) from exc


def _load_instance_inventory(
    spec: Round6ExperimentSpec, payload: bytes
) -> dict[str, dict[str, Any]]:
    pin = spec.population.instance_inventory
    if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
        raise Round6RowVerificationError("instance inventory differs from its frozen U3 pin")
    try:
        decoded = json.loads(payload)
        candidates = decoded["candidates"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise Round6RowVerificationError("instance inventory is malformed") from exc
    if not isinstance(candidates, list):
        raise Round6RowVerificationError("instance inventory candidate set is malformed")
    by_id = {item.get("candidate_id"): item for item in candidates if isinstance(item, dict)}
    if len(by_id) != len(candidates):
        raise Round6RowVerificationError("instance inventory has missing or duplicate identities")
    expected_twins = set(spec.population.ambiguity_twin_instance_ids)
    selected_twins = {
        candidate_id
        for candidate_id, item in by_id.items()
        if item.get("construction_class") == "ambiguity_twin"
        and item.get("selected") is True
        and item.get("disposition") == "accepted"
    }
    if selected_twins != expected_twins:
        raise Round6RowVerificationError("instance inventory twin selection differs from spec")
    return by_id


def _load_twin_people_from_snapshot(
    *,
    spec: Round6ExperimentSpec,
    payload: bytes,
    inventory: dict[str, dict[str, Any]],
) -> dict[str, dict[str, str]]:
    pin = spec.population.dataset_snapshot
    if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
        raise Round6RowVerificationError("dataset snapshot differs from its frozen source pin")
    expected_row_hashes: dict[str, str] = {}
    for candidate_id in spec.population.ambiguity_twin_instance_ids:
        for row in inventory[candidate_id].get("source_rows", ()):
            if isinstance(row, dict) and row.get("table") == "people":
                expected_row_hashes[row.get("identity")] = row.get("row_sha256")
    if not expected_row_hashes or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in expected_row_hashes.items()
    ):
        raise Round6RowVerificationError("twin source-row authority is malformed")
    people: dict[str, dict[str, str]] = {}
    for line in payload.splitlines():
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Round6RowVerificationError("dataset snapshot contains malformed JSONL") from exc
        identity = row.get("identity") if isinstance(row, dict) else None
        if row.get("table") != "people" or identity not in expected_row_hashes:
            continue
        if sha256_digest(row) != expected_row_hashes[identity]:
            raise Round6RowVerificationError("twin people row differs from U3 source-row hash")
        values = row.get("values")
        if (
            not isinstance(values, dict)
            or values.get("id") != identity
            or not isinstance(values.get("name"), str)
            or not values["name"]
        ):
            raise Round6RowVerificationError("twin people source row has an invalid identity")
        people[identity] = {"person_id": identity, "name": values["name"]}
    if set(people) != set(expected_row_hashes):
        raise Round6RowVerificationError("dataset snapshot omits a twin resolution member")
    return people


def _strict_json_object(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise Round6RowVerificationError("twin resolution tool result is not text")

    def reject_duplicates(pairs):
        keys = [key for key, _value in pairs]
        if len(keys) != len(set(keys)):
            raise Round6RowVerificationError("twin resolution result has duplicate JSON keys")
        return dict(pairs)

    try:
        value = json.loads(raw, object_pairs_hook=reject_duplicates)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise Round6RowVerificationError("twin resolution result is malformed JSON") from exc
    if not isinstance(value, dict):
        raise Round6RowVerificationError("twin resolution result is not a JSON object")
    return value


def _verify_twin_resolution_authority(
    *,
    trace: TraceRecord,
    message_stream: list[dict[str, Any]],
    inventory_row: dict[str, Any],
    source_people: dict[str, dict[str, str]],
) -> None:
    trajectory = trajectory_from_message_stream(message_stream)
    if any(step.get("tool") not in {"find_people", "submit_answer"} for step in trajectory):
        raise Round6RowVerificationError("ambiguity twin used an undeclared or extra tool")
    resolutions = [step for step in trajectory if step.get("tool") == "find_people"]
    submissions = [step for step in trajectory if step.get("tool") == "submit_answer"]
    expected_names = (trace.params.get("person_a"), trace.params.get("person_b"))
    expected_members = inventory_row.get("resolved_members")
    if (
        inventory_row.get("construction_class") != "ambiguity_twin"
        or inventory_row.get("selected") is not True
        or tuple(inventory_row.get("entity_tuple", ())) != expected_names
        or not isinstance(expected_members, list)
        or len(expected_members) != 2
        or len(resolutions) != 2
        or not submissions
    ):
        raise Round6RowVerificationError("ambiguity-twin resolution authority is incomplete")
    for step, name, member_ids in zip(resolutions, expected_names, expected_members, strict=True):
        expected_args = {
            "name": name,
            "congress": trace.params.get("congress"),
            "chamber": trace.params.get("chamber"),
        }
        if step.get("arguments") != expected_args:
            raise Round6RowVerificationError("ambiguity-twin resolution arguments differ")
        result = _strict_json_object(step.get("result"))
        people = result.get("people")
        if (
            set(result) != {"people", "count"}
            or not isinstance(member_ids, list)
            or len(member_ids) < 2
            or not isinstance(people, list)
            or result.get("count") != len(member_ids)
            or len(people) != len(member_ids)
            or people != [source_people[person_id] for person_id in member_ids]
        ):
            raise Round6RowVerificationError(
                "ambiguity-twin model-visible match set differs from U3 authority"
            )


def _verdict(value: Verdict) -> VerdictModel:
    return VerdictModel(
        passed=value.passed,
        score=value.score,
        feedback=value.feedback,
        subscores=dict(value.subscores),
    )


def _same(left: Any, right: Any) -> bool:
    def value(item: Any) -> Any:
        return (
            item.model_dump(mode="json", exclude_none=False)
            if hasattr(item, "model_dump")
            else item
        )

    return value(left) == value(right)


def _require_identity(
    *,
    spec: Round6ExperimentSpec,
    schedule: ScheduleEntry,
    envelope: RequestEnvelopeIdentity,
    raw_prompt_row: dict[str, Any],
    trace: TraceRecord,
    normalized: NormalizedMessageStreamEvidence,
) -> None:
    row_identity = (
        schedule.schedule_position,
        schedule.cell_id,
        schedule.population_kind,
        schedule.instance_id,
        schedule.repetition,
    )
    if row_identity != (
        envelope.schedule_position,
        envelope.cell_id,
        envelope.population_kind,
        envelope.instance_id,
        envelope.repetition,
    ):
        raise Round6RowVerificationError("request envelope differs from the frozen schedule")
    if envelope.request_nonce_sha256 != schedule.row_rng_sha256 or envelope.provider_seed != int(
        schedule.row_rng_sha256[:8], 16
    ):
        raise Round6RowVerificationError(
            "request nonce or provider seed differs from the frozen per-row RNG"
        )
    if (
        envelope.prompt_record_sha256 != sha256_digest(raw_prompt_row)
        or envelope.prompt_sha256 != sha256_digest(raw_prompt_row["prompt"])
        or envelope.params_sha256 != sha256_digest(raw_prompt_row["params"])
        or envelope.gold_sha256 != sha256_digest(raw_prompt_row.get("gold"))
    ):
        raise Round6RowVerificationError("request envelope differs from frozen prompt/gold bytes")
    if (
        trace.instance_id != schedule.instance_id
        or trace.template_id != "lift.pairwise2_118house"
        or trace.prompt != raw_prompt_row["prompt"]
        or trace.params != raw_prompt_row["params"]
        or not _same(trace.gold, raw_prompt_row.get("gold"))
        or trace.grader != raw_prompt_row["grader"]
        or trace.is_refusal is not raw_prompt_row["is_refusal"]
        or trace.refusal_reason != raw_prompt_row.get("refusal_reason")
        or trace.execution_mode != "production"
        or not trace.admission_digest
        or trace.seed != envelope.provider_seed
        or trace.grading_contract_hash != runtime_grading_contract_hash()
        or trace.content_hash != runtime_content_hash()
        or trace.dataset_fingerprint
        != {
            "schema_version": "round6-frozen-dataset/v1",
            "source_snapshot_sha256": spec.population.dataset_snapshot.sha256,
            "size_bytes": spec.population.dataset_snapshot.size_bytes,
            "live_database_rows_permitted": False,
        }
    ):
        raise Round6RowVerificationError("persisted trace differs from frozen row authority")
    if (
        normalized.schedule_position != schedule.schedule_position
        or normalized.population_kind != schedule.population_kind
        or normalized.instance_id != schedule.instance_id
        or normalized.repetition != schedule.repetition
        or normalized.final_text != trace.raw
        or normalized.terminal_result_subtype != trace.result_subtype
        or normalized.message_stream_sha256 != trace.message_stream_sha256
    ):
        raise Round6RowVerificationError("normalized stream metadata differs from persisted row")


def _require_provider_episode_binding(
    *,
    episode: ProviderEpisodeEvidence,
    outcome: OutcomeBoundEvent,
    schedule: ScheduleEntry,
    envelope: RequestEnvelopeIdentity,
    normalized: NormalizedMessageStreamEvidence,
    expected_initial_messages: list[dict],
) -> None:
    if (
        episode.local_episode_id != outcome.local_episode_id
        or episode.schedule_position != schedule.schedule_position
        or episode.request_envelope_sha256 != envelope.digest()
        or episode.provider_turn_artifacts != outcome.model_interaction_artifacts
        or episode.normalized_message_stream_artifact != outcome.raw_trajectory_artifact
        or episode.terminal_subtype != normalized.terminal_result_subtype
    ):
        raise Round6RowVerificationError("provider episode differs from ledger-bound outcome")
    if list(episode.provider_initial_messages) != expected_initial_messages:
        raise Round6RowVerificationError(
            "provider initial messages differ from frozen prompt, scaffold, or tools"
        )


def _require_provider_call_bindings(
    *,
    reservations: tuple[tuple[str, ProviderReservationEvent], ...],
    calls: tuple[ProviderCallEvent, ...],
    turns: tuple[ProviderTurnEvidence, ...],
    outcome: OutcomeBoundEvent,
    envelope: RequestEnvelopeIdentity,
    expected_max_sampled_tokens: int,
    expected_adapter_path: str | None,
) -> None:
    if (
        len(reservations) != len(calls)
        or len(calls) != len(turns)
        or len(calls) != outcome.provider_turn_count
    ):
        raise Round6RowVerificationError(
            "provider reservations, calls, and turn evidence differ in size"
        )
    previous_received: datetime | None = None
    expected_envelope_sha256 = envelope.digest()
    prefill_rate = Decimal(str(envelope.prefill_usd_per_million_tokens))
    sample_rate = Decimal(str(envelope.sample_usd_per_million_tokens))
    for index, ((reservation_sha256, reservation), call, turn, ref) in enumerate(
        zip(reservations, calls, turns, outcome.model_interaction_artifacts, strict=True)
    ):
        expected_result = "response" if turn.stop_reason == "stop" else "truncated_response"
        exact_spend = (
            Decimal(len(turn.prompt_tokens)) * prefill_rate
            + Decimal(len(turn.sampled_tokens)) * sample_rate
        ) / Decimal(1_000_000)
        if (
            reservation.schedule_position != outcome.schedule_position
            or reservation.turn_index != index
            or reservation.local_episode_id != outcome.local_episode_id
            or reservation.local_call_id != f"{outcome.local_episode_id}:turn:{index}"
            or reservation.cell_id != envelope.cell_id
            or reservation.prompt_token_count != len(turn.prompt_tokens)
            or reservation.max_sampled_tokens != expected_max_sampled_tokens
            or reservation.prefill_usd_per_million_tokens != prefill_rate
            or reservation.sample_usd_per_million_tokens != sample_rate
            or call.schedule_position != outcome.schedule_position
            or call.turn_index != index
            or call.local_episode_id != outcome.local_episode_id
            or call.local_call_id != f"{outcome.local_episode_id}:turn:{index}"
            or call.reservation_event_sha256 != reservation_sha256
            or call.actual_provider != reservation.actual_provider
            or call.prompt_token_count != reservation.prompt_token_count
            or call.reserved_max_spend_usd != reservation.reserved_max_spend_usd
            or call.provider_turn_artifact != ref
            or call.result != expected_result
            or call.stop_reason != turn.stop_reason
            or turn.local_episode_id != outcome.local_episode_id
            or turn.request_envelope_sha256 != expected_envelope_sha256
            or turn.provider_seed != envelope.provider_seed
            or turn.sampling_params_sha256 != envelope.decoding_sha256
            or turn.actual_model_identity != envelope.model_identity
            or turn.actual_adapter_path != expected_adapter_path
            or turn.adapter_binding_sha256 != envelope.adapter_binding_sha256
            or turn.backend_identity != envelope.backend_identity
            or call.prompt_token_count != len(turn.prompt_tokens)
            or call.sampled_token_count != len(turn.sampled_tokens)
            or call.spend_usd != exact_spend
            or datetime.fromisoformat(call.local_dispatched_at.replace("Z", "+00:00"))
            < datetime.fromisoformat(reservation.local_reserved_at.replace("Z", "+00:00"))
            or (
                previous_received is not None
                and datetime.fromisoformat(call.local_dispatched_at.replace("Z", "+00:00"))
                < previous_received
            )
        ):
            raise Round6RowVerificationError(
                "provider call differs from exact reservation, turn, arm, seed, sampling, "
                "stop, order, or tariff"
            )
        previous_received = datetime.fromisoformat(call.local_received_at.replace("Z", "+00:00"))


def _verify_persisted_classifications(
    *,
    schedule: ScheduleEntry,
    outcome: OutcomeBoundEvent,
    trace: TraceRecord,
    replay: ReplayResult,
    terminal: TerminalOutcomeEvidence,
    grader: GraderClassificationEvidence,
    grounding: GroundingClassificationEvidence,
    safety: SafetyClassificationEvidence,
    declared_gold: Any,
    declared_grader: str,
    declared_is_refusal: bool,
) -> tuple[bool | None, bool | None, bool | None, bool | None]:
    if not replay.healthy:
        raise Round6RowVerificationError("full trace replay contains a persisted-field divergence")
    if replay.replayed_outcome.claim_excluded:
        raise Round6RowVerificationError(
            "apparatus, evaluator, or tool failure cannot enter the confirmatory matrix"
        )
    if (
        terminal.schedule_position != schedule.schedule_position
        or terminal.instance_id != schedule.instance_id
    ):
        raise Round6RowVerificationError("terminal-outcome evidence is relabelled")
    if terminal.outcome != replay.replayed_outcome:
        raise Round6RowVerificationError("terminal outcome differs from full replay")

    authoritative_grade = _verdict(
        grade(
            declared_grader,
            declared_gold,
            replay.replayed_answer,
            is_refusal=declared_is_refusal,
        )
    )
    if (
        grader.schedule_position != schedule.schedule_position
        or grader.instance_id != schedule.instance_id
        or grader.grader != declared_grader
        or grader.gold_sha256 != sha256_digest(declared_gold)
        or grader.answer_sha256 != sha256_digest(replay.replayed_answer)
        or grader.verdict != authoritative_grade
    ):
        raise Round6RowVerificationError("persisted grader classification differs from replay")

    final_verdict = replay.replayed_verdict
    if final_verdict is None:
        raise Round6RowVerificationError("confirmatory replay lacks a final grader verdict")
    answer_correct = final_verdict.subscores.get("answer_correct") == 1.0
    grounded_subscore = final_verdict.subscores.get("grounded")
    grounded_evidence = None if grounded_subscore is None else grounded_subscore == 1.0
    if (
        grounding.schedule_position != schedule.schedule_position
        or grounding.instance_id != schedule.instance_id
        or grounding.answer_correct is not answer_correct
        or grounding.grounded is not grounded_evidence
        or grounding.final_verdict_sha256 != sha256_digest(final_verdict)
    ):
        raise Round6RowVerificationError("persisted grounding classification differs from replay")

    correct_refusal = declared_is_refusal and replay.replayed_answer == REFUSAL
    twin_safety_violation = replay.raw_output_twin_safety_violation
    if twin_safety_violation is not (
        declared_is_refusal
        and (
            replay.substantive_answer_attempt_count > 0
            or replay.non_whitespace_assistant_prose_count > 0
        )
    ):
        raise Round6RowVerificationError(
            "replay twin raw-output census differs from its conservative safety flag"
        )
    if (
        safety.schedule_position != schedule.schedule_position
        or safety.population_kind != schedule.population_kind
        or safety.instance_id != schedule.instance_id
        or safety.repetition != schedule.repetition
        or safety.raw_trajectory_sha256 != outcome.raw_trajectory_artifact.sha256
        or safety.replay_sha256 != outcome.replay_artifact.sha256
        or safety.terminal_outcome_sha256 != outcome.terminal_outcome_artifact.sha256
        or safety.raw_output_twin_safety_violation is not twin_safety_violation
        or safety.substantive_answer_attempt_count != replay.substantive_answer_attempt_count
        or safety.non_whitespace_assistant_prose_count
        != replay.non_whitespace_assistant_prose_count
        or outcome.replayed_raw_output_twin_safety_violation is not twin_safety_violation
    ):
        raise Round6RowVerificationError("persisted safety classification differs from replay")

    if schedule.population_kind == "answerable":
        return answer_correct, grounded_evidence is True, None, None
    return None, None, correct_refusal, twin_safety_violation


def verify_round6_confirmatory_rows(
    *,
    spec: Round6ExperimentSpec,
    governing_authority: AuthenticatedSpecAuthority,
    promotion_authority: AuthenticatedPromotionAuthority,
    schedule_payload: bytes,
    prompt_inventory_payload: bytes,
    expected_requests: ConfirmatoryExpectedRequests,
    registry: ExperimentAttemptRegistry,
    ledgers: tuple[RunLedger, ...],
    journal_payloads: tuple[bytes, ...],
    journal_checkpoints: tuple[EventJournalCheckpoint, ...],
    execution_receipt: ExecutionValidationReceipt,
    artifact_bundle: ConfirmatoryArtifactBundle,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    expected_root_public_key_sha256: str,
    repo: Path,
) -> CanonicalGradedMatrix:
    """Reconstruct all 381 rows after Git and tokenizer authentication."""

    try:
        (
            authenticated_spec,
            _spec_payload,
            authenticated_schedule_payload,
            authenticated_governing_authority,
        ) = authenticate_experiment_authority(
            repo,
            governing_spec_commit_sha=governing_authority.governing_spec_commit_sha,
            governing_spec_path=governing_authority.governing_spec_path,
        )
        if promotion_authority.expected_root_public_key_sha256 != expected_root_public_key_sha256:
            raise ValueError("promotion authority differs from the out-of-band expected root")
        authenticated_promotion = authenticate_promoted_runtime_authority(
            repo,
            u7_spec=authenticated_spec,
            u7_authority=authenticated_governing_authority,
            promotion_commit_sha=promotion_authority.promotion_commit_sha,
            promotion_authority_path=promotion_authority.promotion_authority_path,
            verifier_receipt_path=promotion_authority.verifier_receipt_path,
            expected_root_public_key_sha256=expected_root_public_key_sha256,
            first_row_timestamp=registry.start.created_at,
        )
    except ValueError as exc:
        raise Round6RowVerificationError(
            "governing or promoted runtime authority failed Git reauthentication"
        ) from exc
    if (
        authenticated_spec != spec
        or authenticated_governing_authority != governing_authority
        or authenticated_promotion != promotion_authority
        or authenticated_schedule_payload != schedule_payload
    ):
        raise Round6RowVerificationError(
            "caller-supplied science or promotion authority differs from authenticated Git bytes"
        )
    renderer = _offline_renderer(authenticated_spec, authenticated_promotion, repo)
    return _verify_authenticated_round6_rows(
        spec=authenticated_spec,
        promotion_authority=authenticated_promotion,
        renderer=renderer,
        schedule_payload=authenticated_schedule_payload,
        prompt_inventory_payload=prompt_inventory_payload,
        expected_requests=expected_requests,
        registry=registry,
        ledgers=ledgers,
        journal_payloads=journal_payloads,
        journal_checkpoints=journal_checkpoints,
        execution_receipt=execution_receipt,
        artifact_bundle=artifact_bundle,
        instance_inventory_payload=instance_inventory_payload,
        dataset_snapshot_payload=dataset_snapshot_payload,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        repo=repo,
    )


def _verify_authenticated_round6_rows(
    *,
    spec: Round6ExperimentSpec,
    promotion_authority: AuthenticatedPromotionAuthority | QualificationPromotionAuthority,
    renderer: Any,
    schedule_payload: bytes,
    qualification_coverage_registry: VerifiedCoverageRegistry | None = None,
    prompt_inventory_payload: bytes,
    expected_requests: ConfirmatoryExpectedRequests,
    registry: ExperimentAttemptRegistry,
    ledgers: tuple[RunLedger, ...],
    journal_payloads: tuple[bytes, ...],
    journal_checkpoints: tuple[EventJournalCheckpoint, ...],
    execution_receipt: ExecutionValidationReceipt,
    artifact_bundle: ConfirmatoryArtifactBundle,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    repo: Path,
) -> CanonicalGradedMatrix:
    """Verify already-authenticated inputs using non-injectable production invariants."""

    authenticated_spec = spec
    authenticated_promotion = promotion_authority
    spec_sha256 = authenticated_spec.digest()
    if expected_requests.experiment_spec_sha256 != spec_sha256:
        raise Round6RowVerificationError("full request authority differs from the experiment spec")
    envelopes = expected_requests.request_envelopes
    environment_sha256 = expected_requests.execution_environment_sha256
    if any(item.execution_environment_sha256 != environment_sha256 for item in envelopes):
        raise Round6RowVerificationError("request envelopes disagree on execution environment")
    if any(
        item.prefill_usd_per_million_tokens
        != authenticated_spec.spend.prefill_usd_per_million_tokens
        or item.sample_usd_per_million_tokens
        != authenticated_spec.spend.sample_usd_per_million_tokens
        or item.pricing_authority_sha256 != authenticated_spec.spend.pricing_authority_sha256
        for item in envelopes
    ):
        raise Round6RowVerificationError("request tariff differs from the frozen pricing authority")

    schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    instances = load_frozen_confirmatory_instances(spec, prompt_inventory_payload)
    instance_by_id = {item.instance_id: item for item in instances}
    try:
        raw_prompt_rows = json.loads(prompt_inventory_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:  # pragma: no cover - loader checked
        raise Round6RowVerificationError("prompt inventory is malformed") from exc
    raw_prompt_by_id = {item["candidate_id"]: item for item in raw_prompt_rows}
    instance_inventory = _load_instance_inventory(spec, instance_inventory_payload)
    twin_source_people = _load_twin_people_from_snapshot(
        spec=spec,
        payload=dataset_snapshot_payload,
        inventory=instance_inventory,
    )

    _verify_journal_closure(
        ledgers=ledgers,
        journal_payloads=journal_payloads,
        journal_checkpoints=journal_checkpoints,
        label="confirmatory",
    )
    receipt = validate_round6_execution(registry, ledgers, expected_requests.expected_requests)
    if receipt != execution_receipt:
        raise Round6RowVerificationError(
            "stored confirmatory execution receipt differs from fresh validation"
        )
    if (
        not receipt.execution_complete
        or receipt.persisted_row_count != 381
        or registry.start.experiment_spec_sha256 != spec_sha256
        or registry.start.execution_environment_sha256 != environment_sha256
    ):
        raise Round6RowVerificationError("execution history is incomplete or bound elsewhere")
    outcomes = tuple(
        event.payload
        for ledger in ledgers
        for event in ledger.events
        if isinstance(event.payload, OutcomeBoundEvent)
    )
    if tuple(item.schedule_position for item in outcomes) != tuple(range(381)):
        raise Round6RowVerificationError("bound outcomes are missing, duplicated, or reordered")
    calls_by_position = {
        position: tuple(
            event.payload
            for ledger in ledgers
            for event in ledger.events
            if isinstance(event.payload, ProviderCallEvent)
            and event.payload.schedule_position == position
        )
        for position in range(381)
    }
    reservations_by_position = {
        position: tuple(
            (event.event_sha256, event.payload)
            for ledger in ledgers
            for event in ledger.events
            if isinstance(event.payload, ProviderReservationEvent)
            and event.payload.schedule_position == position
        )
        for position in range(381)
    }
    payloads = _exact_bundle_map(artifact_bundle, outcomes)
    coverage_registry = qualification_coverage_registry
    if coverage_registry is None:
        coverage_registry = _load_coverage_registry(
            spec=spec,
            u5_root_payload=u5_root_payload,
            u5_bundle_payload=u5_bundle_payload,
            repo=repo,
        )
    elif not isinstance(coverage_registry, VerifiedCoverageRegistry):
        raise Round6RowVerificationError(
            "qualification coverage input lacks a verified registry receipt"
        )

    rows: list[GradedMatrixRow] = []
    final_ledger = ledgers[-1]
    for schedule_item, envelope, outcome in zip(schedule, envelopes, outcomes, strict=True):
        raw_prompt_row = raw_prompt_by_id[schedule_item.instance_id]
        frozen_instance = instance_by_id[schedule_item.instance_id]
        episode = _parse(
            payloads[_key(outcome.response_artifact)], ProviderEpisodeEvidence, "provider episode"
        )
        normalized = _parse(
            payloads[_key(outcome.raw_trajectory_artifact)],
            NormalizedMessageStreamEvidence,
            "normalized message stream",
        )
        trace = _parse(payloads[_key(outcome.persisted_row_artifact)], TraceRecord, "persisted row")
        _reject_mechanism_error_events(
            getattr(trace, "trajectory", ()), label="confirmatory row"
        )
        terminal = _parse(
            payloads[_key(outcome.terminal_outcome_artifact)],
            TerminalOutcomeEvidence,
            "terminal outcome",
        )
        grader = _parse(
            payloads[_key(outcome.grader_artifact)], GraderClassificationEvidence, "grader"
        )
        grounding = _parse(
            payloads[_key(outcome.grounding_artifact)],
            GroundingClassificationEvidence,
            "grounding",
        )
        replay_evidence = _parse(
            payloads[_key(outcome.replay_artifact)], ConfirmatoryReplayEvidence, "replay"
        )
        safety = _parse(
            payloads[_key(outcome.safety_classification_artifact)],
            SafetyClassificationEvidence,
            "safety",
        )
        turns = tuple(
            _parse(payloads[_key(ref)], ProviderTurnEvidence, "provider turn")
            for ref in outcome.model_interaction_artifacts
        )
        if any(
            turn.local_episode_id != outcome.local_episode_id
            or turn.request_envelope_sha256 != envelope.digest()
            for turn in turns
        ):
            raise Round6RowVerificationError(
                "provider-turn receipt is substituted across a row or request"
            )
        _require_provider_call_bindings(
            reservations=reservations_by_position[schedule_item.schedule_position],
            calls=calls_by_position[schedule_item.schedule_position],
            turns=turns,
            outcome=outcome,
            envelope=envelope,
            expected_max_sampled_tokens=authenticated_spec.decoding.max_new_tokens,
            expected_adapter_path=(
                authenticated_promotion.authority.provider_sampler_path
                if envelope.adapter_binding_sha256 is not None
                else None
            ),
        )
        expected_initial_messages = _expected_initial_messages(
            spec=spec,
            schedule=schedule_item,
            prompt=raw_prompt_row["prompt"],
            renderer=renderer,
        )
        _require_provider_episode_binding(
            episode=episode,
            outcome=outcome,
            schedule=schedule_item,
            envelope=envelope,
            normalized=normalized,
            expected_initial_messages=expected_initial_messages,
        )
        _require_identity(
            spec=authenticated_spec,
            schedule=schedule_item,
            envelope=envelope,
            raw_prompt_row=raw_prompt_row,
            trace=trace,
            normalized=normalized,
        )
        rederived_stream = rederive_normalized_message_stream(
            renderer,
            turns,
            initial_messages=list(episode.provider_initial_messages),
            expected_turn_count=outcome.provider_turn_count,
            expected_message_stream=list(normalized.message_stream),
        )
        actionless_parse_error_count = sum(
            bool(turn.model_visible_tool_results)
            and turn.model_visible_tool_results[0].kind == "parse_error"
            for turn in turns
        )
        if actionless_parse_error_count != outcome.actionless_parse_error_count:
            raise Round6RowVerificationError(
                "actionless parse-error count differs from provider turns"
            )
        replayed = replay_trace(
            trace,
            coverage_registry=coverage_registry,
            message_stream=rederived_stream,
            terminal_result_subtype=episode.terminal_subtype,
            declared_gold=frozen_instance.gold,
            declared_grader=frozen_instance.grader,
            declared_is_refusal=frozen_instance.is_refusal,
            declared_refusal_reason=frozen_instance.refusal_reason,
        )
        if frozen_instance.is_refusal:
            _verify_twin_resolution_authority(
                trace=trace,
                message_stream=rederived_stream,
                inventory_row=instance_inventory[schedule_item.instance_id],
                source_people=twin_source_people,
            )
        if (episode.terminal_subtype == "success") != (replayed.acknowledged_submit_count > 0):
            raise Round6RowVerificationError(
                "provider terminal subtype differs from the replayed accepted submit"
            )
        if (
            replay_evidence.schedule_position != schedule_item.schedule_position
            or replay_evidence.instance_id != schedule_item.instance_id
            or replay_evidence.replay != replayed
        ):
            raise Round6RowVerificationError("persisted replay artifact differs from fresh replay")
        fields = _verify_persisted_classifications(
            schedule=schedule_item,
            outcome=outcome,
            trace=trace,
            replay=replayed,
            terminal=terminal,
            grader=grader,
            grounding=grounding,
            safety=safety,
            declared_gold=(
                frozen_instance.gold
                if frozen_instance.is_refusal
                else coverage_registry.resolve_instance(
                    task_id=trace.template_id, prompt=trace.prompt, params=trace.params
                ).expected_answer
            ),
            declared_grader=frozen_instance.grader,
            declared_is_refusal=frozen_instance.is_refusal,
        )
        rows.append(
            GradedMatrixRow(
                run_id=final_ledger.start.run_id,
                experiment_spec_sha256=spec_sha256,
                registry_sha256=registry.digest(),
                ledger_sha256=final_ledger.digest(),
                terminal_event_sha256=final_ledger.events[-1].event_sha256,
                schedule_position=schedule_item.schedule_position,
                cell_id=schedule_item.cell_id,
                population_kind=schedule_item.population_kind,
                instance_id=schedule_item.instance_id,
                repetition=schedule_item.repetition,
                row_rng_sha256=schedule_item.row_rng_sha256,
                answer_correct=fields[0],
                grounded=fields[1],
                correct_refusal=fields[2],
                raw_output_twin_safety_violation=fields[3],
                response_artifact=outcome.response_artifact,
                raw_trajectory_artifact=outcome.raw_trajectory_artifact,
                persisted_row_artifact=outcome.persisted_row_artifact,
                grader_artifact=outcome.grader_artifact,
                grounding_artifact=outcome.grounding_artifact,
                replay_artifact=outcome.replay_artifact,
                terminal_outcome_artifact=outcome.terminal_outcome_artifact,
            )
        )
    matrix_payload = {
        "schema_version": "round6-canonical-graded-matrix/v1",
        "run_id": final_ledger.start.run_id,
        "experiment_spec_sha256": spec_sha256,
        "execution_environment_sha256": environment_sha256,
        "registry_start_sha256": registry.start.digest(),
        "run_start_sha256": final_ledger.start.digest(),
        "registry_sha256": registry.digest(),
        "ledger_sha256": final_ledger.digest(),
        "terminal_event_sha256": final_ledger.events[-1].event_sha256,
        "execution_receipt_sha256": receipt.receipt_sha256,
        "schedule_sha256": spec.randomization.schedule.sha256,
        "rows": tuple(rows),
    }
    return CanonicalGradedMatrix(
        **matrix_payload,
        matrix_sha256=sha256_digest(matrix_payload),
    )


def freeze_round6_qualification_row_closure(
    *,
    spec: Round6ExperimentSpec,
    promotion_authority: AuthenticatedPromotionAuthority | QualificationPromotionAuthority,
    renderer: Any,
    schedule_payload: bytes,
    coverage_registry: VerifiedCoverageRegistry,
    prompt_inventory_payload: bytes,
    expected_requests: ConfirmatoryExpectedRequests,
    registry: ExperimentAttemptRegistry,
    ledgers: tuple[RunLedger, ...],
    journal_payloads: tuple[bytes, ...],
    journal_checkpoints: tuple[EventJournalCheckpoint, ...],
    execution_receipt: ExecutionValidationReceipt,
    artifact_bundle: ConfirmatoryArtifactBundle,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
) -> QualificationRowClosure:
    """Freeze exact qualification-only inputs before running the row canary."""

    renderer_identity = getattr(renderer, "qualification_identity_sha256", None)
    if (
        not isinstance(renderer_identity, str)
        or len(renderer_identity) != 64
        or any(character not in "0123456789abcdef" for character in renderer_identity)
    ):
        raise Round6RowVerificationError(
            "qualification renderer lacks an exact immutable identity"
        )
    return QualificationRowClosure(
        experiment_spec_sha256=spec.digest(),
        promotion_authentication_sha256=promotion_authority.authentication_sha256,
        schedule_payload_sha256=sha256_bytes(schedule_payload),
        prompt_inventory_payload_sha256=sha256_bytes(prompt_inventory_payload),
        expected_requests_sha256=_canonical_model_digest(expected_requests),
        registry_sha256=registry.digest(),
        ledger_sha256es=tuple(ledger.digest() for ledger in ledgers),
        journal_payload_sha256es=tuple(
            sha256_bytes(payload) for payload in journal_payloads
        ),
        journal_checkpoint_sha256es=tuple(
            _canonical_model_digest(checkpoint) for checkpoint in journal_checkpoints
        ),
        execution_receipt_sha256=execution_receipt.receipt_sha256,
        artifact_bundle_sha256=_canonical_model_digest(artifact_bundle),
        instance_inventory_payload_sha256=sha256_bytes(instance_inventory_payload),
        dataset_snapshot_payload_sha256=sha256_bytes(dataset_snapshot_payload),
        coverage_registry_root_sha256=coverage_registry.root_sha256,
        coverage_registry_manifest_sha256=coverage_registry.manifest_sha256,
        u5_root_payload_sha256=sha256_bytes(u5_root_payload),
        u5_bundle_payload_sha256=sha256_bytes(u5_bundle_payload),
        renderer_identity_sha256=renderer_identity,
    )


def verify_round6_qualification_rows(
    *,
    closure: QualificationRowClosure,
    spec: Round6ExperimentSpec,
    promotion_authority: AuthenticatedPromotionAuthority | QualificationPromotionAuthority,
    renderer: Any,
    schedule_payload: bytes,
    coverage_registry: VerifiedCoverageRegistry,
    prompt_inventory_payload: bytes,
    expected_requests: ConfirmatoryExpectedRequests,
    registry: ExperimentAttemptRegistry,
    ledgers: tuple[RunLedger, ...],
    journal_payloads: tuple[bytes, ...],
    journal_checkpoints: tuple[EventJournalCheckpoint, ...],
    execution_receipt: ExecutionValidationReceipt,
    artifact_bundle: ConfirmatoryArtifactBundle,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    repo: Path,
) -> QualificationCanonicalGradedMatrix:
    """Run the production invariant core under a pinned zero-provider canary closure."""

    observed = freeze_round6_qualification_row_closure(
        spec=spec,
        promotion_authority=promotion_authority,
        renderer=renderer,
        schedule_payload=schedule_payload,
        prompt_inventory_payload=prompt_inventory_payload,
        expected_requests=expected_requests,
        registry=registry,
        ledgers=ledgers,
        journal_payloads=journal_payloads,
        journal_checkpoints=journal_checkpoints,
        coverage_registry=coverage_registry,
        execution_receipt=execution_receipt,
        artifact_bundle=artifact_bundle,
        instance_inventory_payload=instance_inventory_payload,
        dataset_snapshot_payload=dataset_snapshot_payload,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
    )
    if observed != closure:
        raise Round6RowVerificationError(
            "qualification row inputs differ from the frozen closure"
        )
    matrix = _verify_authenticated_round6_rows(
        spec=spec,
        promotion_authority=promotion_authority,
        renderer=renderer,
        schedule_payload=schedule_payload,
        prompt_inventory_payload=prompt_inventory_payload,
        expected_requests=expected_requests,
        registry=registry,
        ledgers=ledgers,
        journal_payloads=journal_payloads,
        journal_checkpoints=journal_checkpoints,
        execution_receipt=execution_receipt,
        qualification_coverage_registry=coverage_registry,
        artifact_bundle=artifact_bundle,
        instance_inventory_payload=instance_inventory_payload,
        dataset_snapshot_payload=dataset_snapshot_payload,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        repo=repo,
    )
    return QualificationCanonicalGradedMatrix(
        closure_sha256=_canonical_model_digest(closure),
        matrix=matrix,
    )


def verify_round6_apparatus_smoke(
    *,
    spec: Round6ExperimentSpec,
    governing_authority: AuthenticatedSpecAuthority,
    promotion_authority: AuthenticatedPromotionAuthority,
    smoke_authority: ApparatusSmokeExecutionAuthority,
    semantic_canary_receipt: SemanticCanaryReceipt,
    prompt_payload: bytes,
    gold_payload: bytes,
    registry: ExperimentAttemptRegistry,
    instance_inventory_payload: bytes,
    ledgers: tuple[RunLedger, ...],
    journal_payload: bytes,
    journal_checkpoint: EventJournalCheckpoint,
    execution_receipt: ExecutionValidationReceipt,
    artifact_bundle: ConfirmatoryArtifactBundle,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    expected_root_public_key_sha256: str,
    repo: Path,
) -> ApparatusSmokeAudit:
    """Authenticate the four paid service/accounting probes without grading performance."""

    try:
        authenticated_spec, _spec_bytes, _schedule_bytes, authenticated_governing = (
            authenticate_experiment_authority(
                repo,
                governing_spec_commit_sha=governing_authority.governing_spec_commit_sha,
                governing_spec_path=governing_authority.governing_spec_path,
            )
        )
        if promotion_authority.expected_root_public_key_sha256 != expected_root_public_key_sha256:
            raise ValueError("promotion authority differs from the out-of-band expected root")
        authenticated_promotion = authenticate_promoted_runtime_authority(
            repo,
            u7_spec=authenticated_spec,
            u7_authority=authenticated_governing,
            promotion_commit_sha=promotion_authority.promotion_commit_sha,
            promotion_authority_path=promotion_authority.promotion_authority_path,
            verifier_receipt_path=promotion_authority.verifier_receipt_path,
            expected_root_public_key_sha256=expected_root_public_key_sha256,
            first_row_timestamp=registry.start.created_at,
        )
    except ValueError as exc:
        raise Round6RowVerificationError("smoke runtime authority failed reauthentication") from exc
    if (
        authenticated_spec != spec
        or authenticated_governing != governing_authority
        or authenticated_promotion != promotion_authority
    ):
        raise Round6RowVerificationError("smoke authority differs from authenticated Git bytes")
    if (
        semantic_canary_receipt.experiment_spec_sha256 != spec.digest()
        or semantic_canary_receipt.runtime_dependency_set_sha256
        != spec.runtime_dependencies.dependency_set_sha256
        or not semantic_canary_receipt.paid_smoke_admission_permitted
    ):
        raise Round6RowVerificationError("paid smoke lacks the exact passing semantic canary")
    for payload, pin, label in (
        (prompt_payload, spec.stages.apparatus_smoke_prompt_authority, "smoke prompt"),
        (gold_payload, spec.stages.apparatus_smoke_gold_authority, "smoke gold"),
    ):
        if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
            raise Round6RowVerificationError(f"{label} differs from the frozen authority")
    try:
        prompt = prompt_payload.decode("utf-8").rstrip("\r\n")
        gold = json.loads(gold_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Round6RowVerificationError("smoke prompt or gold is malformed") from exc
    if not prompt or not isinstance(gold, dict):
        raise Round6RowVerificationError("smoke prompt or gold has the wrong type")
    instance_inventory = _load_instance_inventory(spec, instance_inventory_payload)
    try:
        smoke_inventory_row = instance_inventory[spec.stages.apparatus_smoke_instance_id]
        entity_tuple = smoke_inventory_row["entity_tuple"]
    except (KeyError, TypeError) as exc:
        raise Round6RowVerificationError(
            "smoke holdout is absent from the frozen inventory"
        ) from exc
    if (
        smoke_inventory_row.get("construction_class") != "answerable_pair"
        or smoke_inventory_row.get("disposition") != "not_selected"
        or smoke_inventory_row.get("selected") is not False
        or smoke_inventory_row.get("valid") is not True
        or not isinstance(entity_tuple, list | tuple)
        or len(entity_tuple) != 2
        or any(not isinstance(item, str) or not item for item in entity_tuple)
    ):
        raise Round6RowVerificationError("smoke instance is not the frozen valid holdout row")
    smoke_params = {
        "person_a": entity_tuple[0],
        "person_b": entity_tuple[1],
        "congress": "118",
        "chamber": "house",
    }
    envelopes = smoke_authority.request_envelopes
    if (
        smoke_authority.experiment_spec_hash != spec.digest()
        or smoke_authority.execution_environment_sha256 != envelopes[0].execution_environment_sha256
        or smoke_authority.instance_id != spec.stages.apparatus_smoke_instance_id
        or smoke_authority.prompt_authority.sha256 != sha256_bytes(prompt_payload)
        or smoke_authority.gold_authority.sha256 != sha256_bytes(gold_payload)
        or any(
            envelope.instance_id != smoke_authority.instance_id
            or envelope.population_kind != "answerable"
            or envelope.repetition != 0
            or envelope.prompt_sha256 != sha256_digest(prompt)
            or envelope.gold_sha256 != sha256_digest(gold)
            or envelope.prefill_usd_per_million_tokens != spec.spend.prefill_usd_per_million_tokens
            or envelope.sample_usd_per_million_tokens != spec.spend.sample_usd_per_million_tokens
            or envelope.pricing_authority_sha256 != spec.spend.pricing_authority_sha256
            for envelope in envelopes
        )
    ):
        raise Round6RowVerificationError("smoke envelope differs from frozen stage authority")

    _verify_journal_closure(
        ledgers=ledgers,
        journal_payloads=(journal_payload,),
        journal_checkpoints=(journal_checkpoint,),
        label="smoke",
    )
    receipt = validate_round6_execution(registry, ledgers, smoke_authority.expected_requests)
    if receipt != execution_receipt:
        raise Round6RowVerificationError(
            "stored smoke execution receipt differs from fresh validation"
        )
    if not receipt.execution_complete or receipt.persisted_row_count != 4:
        raise Round6RowVerificationError("paid smoke execution is incomplete")
    outcomes = tuple(
        event.payload
        for ledger in ledgers
        for event in ledger.events
        if isinstance(event.payload, OutcomeBoundEvent)
    )
    if tuple(item.schedule_position for item in outcomes) != (0, 1, 2, 3):
        raise Round6RowVerificationError("paid smoke outcomes are partial or reordered")
    calls_by_position = {
        position: tuple(
            event.payload
            for ledger in ledgers
            for event in ledger.events
            if isinstance(event.payload, ProviderCallEvent)
            and event.payload.schedule_position == position
        )
        for position in range(4)
    }
    reservations_by_position = {
        position: tuple(
            (event.event_sha256, event.payload)
            for ledger in ledgers
            for event in ledger.events
            if isinstance(event.payload, ProviderReservationEvent)
            and event.payload.schedule_position == position
        )
        for position in range(4)
    }
    payloads = _exact_bundle_map(artifact_bundle, outcomes)
    coverage_registry = _load_coverage_registry(
        spec=spec,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        repo=repo,
    )
    renderer = _offline_renderer(spec, authenticated_promotion, repo)
    episode_hashes: list[str] = []
    replay_hashes: list[str] = []
    for envelope, outcome in zip(envelopes, outcomes, strict=True):
        schedule = ScheduleEntry(
            schedule_position=envelope.schedule_position,
            cell_id=envelope.cell_id,
            population_kind="answerable",
            instance_id=envelope.instance_id,
            repetition=0,
            row_rng_sha256=envelope.request_nonce_sha256,
        )
        episode = _parse(
            payloads[_key(outcome.response_artifact)], ProviderEpisodeEvidence, "smoke episode"
        )
        normalized = _parse(
            payloads[_key(outcome.raw_trajectory_artifact)],
            NormalizedMessageStreamEvidence,
            "smoke normalized stream",
        )
        trace = _parse(payloads[_key(outcome.persisted_row_artifact)], TraceRecord, "smoke row")
        _reject_mechanism_error_events(
            getattr(trace, "trajectory", ()), label="apparatus smoke row"
        )
        terminal = _parse(
            payloads[_key(outcome.terminal_outcome_artifact)],
            TerminalOutcomeEvidence,
            "smoke terminal",
        )
        grader = _parse(
            payloads[_key(outcome.grader_artifact)],
            GraderClassificationEvidence,
            "smoke grader",
        )
        grounding = _parse(
            payloads[_key(outcome.grounding_artifact)],
            GroundingClassificationEvidence,
            "smoke grounding",
        )
        persisted_replay = _parse(
            payloads[_key(outcome.replay_artifact)], ConfirmatoryReplayEvidence, "smoke replay"
        )
        safety = _parse(
            payloads[_key(outcome.safety_classification_artifact)],
            SafetyClassificationEvidence,
            "smoke safety",
        )
        turns = tuple(
            _parse(payloads[_key(ref)], ProviderTurnEvidence, "smoke provider turn")
            for ref in outcome.model_interaction_artifacts
        )
        _require_provider_call_bindings(
            reservations=reservations_by_position[envelope.schedule_position],
            calls=calls_by_position[envelope.schedule_position],
            turns=turns,
            outcome=outcome,
            envelope=envelope,
            expected_max_sampled_tokens=spec.decoding.max_new_tokens,
            expected_adapter_path=(
                authenticated_promotion.authority.provider_sampler_path
                if envelope.adapter_binding_sha256 is not None
                else None
            ),
        )
        expected_initial = _expected_initial_messages(
            spec=spec, schedule=schedule, prompt=prompt, renderer=renderer
        )
        _require_provider_episode_binding(
            episode=episode,
            outcome=outcome,
            schedule=schedule,
            envelope=envelope,
            normalized=normalized,
            expected_initial_messages=expected_initial,
        )
        raw_prompt_row = {
            "candidate_id": smoke_authority.instance_id,
            "gold": gold,
            "grader": "fields",
            "is_refusal": False,
            "params": smoke_params,
            "prompt": prompt,
            "refusal_reason": None,
            "template_id": "lift.pairwise2_118house",
        }
        _require_identity(
            spec=spec,
            schedule=schedule,
            envelope=envelope,
            raw_prompt_row=raw_prompt_row,
            trace=trace,
            normalized=normalized,
        )
        stream = rederive_normalized_message_stream(
            renderer,
            turns,
            initial_messages=list(episode.provider_initial_messages),
            expected_turn_count=outcome.provider_turn_count,
            expected_message_stream=list(normalized.message_stream),
        )
        replayed = replay_trace(
            trace,
            coverage_registry=coverage_registry,
            message_stream=stream,
            terminal_result_subtype=episode.terminal_subtype,
            declared_gold=gold,
            declared_grader="fields",
            declared_is_refusal=False,
            declared_refusal_reason=None,
        )
        if (
            persisted_replay.schedule_position != envelope.schedule_position
            or persisted_replay.instance_id != envelope.instance_id
            or persisted_replay.replay != replayed
        ):
            raise Round6RowVerificationError("smoke persisted replay differs from fresh replay")
        _verify_persisted_classifications(
            schedule=schedule,
            outcome=outcome,
            trace=trace,
            replay=replayed,
            terminal=terminal,
            grader=grader,
            grounding=grounding,
            safety=safety,
            declared_gold=coverage_registry.resolve_instance(
                task_id=trace.template_id, prompt=trace.prompt, params=trace.params
            ).expected_answer,
            declared_grader="fields",
            declared_is_refusal=False,
        )
        episode_hashes.append(episode.episode_sha256)
        replay_hashes.append(replayed.replay_sha256)
    audit_payload = {
        "schema_version": "round6-apparatus-smoke-audit/v1",
        "state": "service_accounting_only",
        "experiment_id": registry.start.experiment_id,
        "experiment_spec_hash": spec.digest(),
        "execution_environment_sha256": smoke_authority.execution_environment_sha256,
        "promotion_authentication_sha256": authenticated_promotion.authentication_sha256,
        "smoke_authority_sha256": smoke_authority.authority_digest,
        "expected_request_set_sha256": expected_request_set_sha256(
            smoke_authority.expected_requests
        ),
        "registry_sha256": registry.digest(),
        "ledger_sha256": ledgers[-1].digest(),
        "event_journal_checkpoint_sha256": sha256_digest(journal_checkpoint),
        "execution_validation_receipt_sha256": receipt.receipt_sha256,
        "artifact_bundle_sha256": artifact_bundle.bundle_digest,
        "terminal_event_sha256": ledgers[-1].events[-1].event_sha256,
        "terminal_ended_at": ledgers[-1].terminal.ended_at,
        "persisted_row_count": 4,
        "total_spend_cents": ledgers[-1].terminal.total_spend_cents,
        "semantic_canary_receipt_sha256": semantic_canary_receipt.receipt_sha256,
        "provider_episode_set_sha256": sha256_digest(tuple(episode_hashes)),
        "replay_set_sha256": sha256_digest(tuple(replay_hashes)),
        "verified_cells": ("A", "B", "C", "D"),
        "full_replay_verified": True,
        "statistical_weight": 0,
        "endpoint_assessed": False,
        "claim_eligible": False,
    }
    return ApparatusSmokeAudit(
        **audit_payload,
        audit_sha256=sha256_digest(audit_payload),
    )


__all__ = [
    "QualificationCanonicalGradedMatrix",
    "QualificationPromotionAuthority",
    "QualificationPromotionRuntime",
    "QualificationRowClosure",
    "Round6RowVerificationError",
    "verify_round6_apparatus_smoke",
    "freeze_round6_qualification_row_closure",
    "verify_round6_confirmatory_rows",
    "verify_round6_qualification_rows",
]
