"""Zero-fallback production episode driver for the frozen Round-6 contract.

The executor owns ordering, admission, and the durable journal.  This module owns the
model/evaluator seam: it serves the product tools exclusively from the authenticated
source snapshot, constructs the private admitted OpenModel solver, and publishes every
byte needed to replay a completed episode.  It deliberately has no live-database path.
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from lab.graders import grade
from lab.grounding import ground_answer, grounding_eligible
from lab.harness import Instance
from lab.harness_frame import (
    ROUND6_PAIRWISE_RETRY,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY,
    config_hash,
)
from lab.openmodel_driver import (
    ProviderCallObservation,
    ProviderEpisodeEvidence,
    ProviderTurnEvidence,
    _create_admitted_round6_solver,
    mechanism_error_events,
)
from lab.trace import RunContext, build_record, content_hash, grading_contract_hash

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .coverage import (
    CoverageAssessmentStatus,
    assess_pairwise_coverage,
    load_verified_u5_successor_coverage_registry,
)
from .experiment_spec import (
    AdapterBinding,
    AuthenticatedPromotionAuthority,
    ExecutionEnvironmentClosure,
    RequestEnvelopeIdentity,
    Round6ExperimentSpec,
    load_frozen_confirmatory_instances,
)
from .models import ArtifactRef, AuthorityModel
from .outcomes import classify_episode_outcome
from .replay import replay_trace
from .reporting import (
    ConfirmatoryArtifactBundle,
    ConfirmatoryArtifactPayload,
    ConfirmatoryReplayEvidence,
    GraderClassificationEvidence,
    GroundingClassificationEvidence,
    NormalizedMessageStreamEvidence,
    SafetyClassificationEvidence,
    TerminalOutcomeEvidence,
)
from .round6_execution import (
    IncidentEvent,
    OutcomeBoundEvent,
    ProviderCallEvent,
    load_event_journal,
)
from .source_snapshot import canonical_document_bytes


class Round6ProductionDriverError(RuntimeError):
    """A production episode cannot truthfully enter the Round-6 ledger."""


class Round6MechanismError(Round6ProductionDriverError):
    """A retained harness failure makes the episode apparatus-failed, never gradable."""

    def __init__(self, trajectory: Any) -> None:
        events = mechanism_error_events(trajectory)
        if not events:
            raise ValueError("Round6MechanismError requires retained mechanism-error evidence")
        self.evidence_payload = {
            "schema_version": "round6-mechanism-error/v1",
            "mechanism_error_events": events,
            "trajectory_sha256": sha256_digest(trajectory),
        }
        # The executor durably binds exception detail into its incident evidence artifact.
        super().__init__(canonical_json_bytes(self.evidence_payload).decode("utf-8"))


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_once(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("artifact write made no progress")
            view = view[written:]
        os.fsync(descriptor)
    except BaseException:
        os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    else:
        os.close(descriptor)
    try:
        os.link(temporary, path)
    except FileExistsError:
        if path.read_bytes() != payload:
            raise Round6ProductionDriverError("content-addressed artifact path was substituted")
    finally:
        temporary.unlink(missing_ok=True)


class _ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._payloads: dict[tuple[str, str, int, str | None], ConfirmatoryArtifactPayload] = {}

    def put(self, value: Any, *, label: str) -> ArtifactRef:
        payload = value if isinstance(value, bytes) else canonical_json_bytes(value)
        digest = sha256_bytes(payload)
        relative = Path("round6-artifacts") / digest[:2] / f"{digest}-{label}.json"
        _atomic_write_once(self.root / relative, payload)
        ref = ArtifactRef(
            uri=relative.as_posix(),
            sha256=digest,
            size_bytes=len(payload),
            media_type="application/json",
        )
        key = (ref.uri, ref.sha256, len(payload), ref.media_type)
        if key in self._payloads:
            raise Round6ProductionDriverError("artifact role was published twice")
        item = ConfirmatoryArtifactPayload(
            artifact=ref,
            payload_base64=__import__("base64").b64encode(payload).decode("ascii"),
        )
        self._payloads[key] = item
        return ref

    def bundle(self) -> ConfirmatoryArtifactBundle:
        items = tuple(sorted(self._payloads.values(), key=lambda item: item.artifact.uri))
        values = {
            "schema_version": "round6-confirmatory-artifact-bundle/v1",
            "artifacts": items,
        }
        return ConfirmatoryArtifactBundle(**values, bundle_digest=sha256_digest(values))


def _parse_snapshot(
    spec: Round6ExperimentSpec,
    environment: ExecutionEnvironmentClosure,
    payload: bytes,
) -> tuple[dict[str, tuple[dict[str, Any], ...]], dict[tuple[str, str], dict[str, Any]]]:
    pin = spec.population.dataset_snapshot
    if (
        len(payload) != pin.size_bytes
        or sha256_bytes(payload) != pin.sha256
        or environment.source_snapshot.uri != pin.path
        or environment.source_snapshot.sha256 != pin.sha256
        or environment.source_snapshot.size_bytes != pin.size_bytes
        or environment.source_snapshot.media_type != "application/x-ndjson"
    ):
        raise Round6ProductionDriverError("source snapshot differs from the exact frozen authority")
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(payload.splitlines(keepends=True), start=1):
        if not line.endswith(b"\n"):
            raise Round6ProductionDriverError(f"source snapshot row {number} lacks newline")
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Round6ProductionDriverError("source snapshot contains malformed JSONL") from exc
        if not isinstance(row, dict) or canonical_json_bytes(row) + b"\n" != line:
            raise Round6ProductionDriverError("source snapshot contains noncanonical JSONL")
        if (
            set(row) != {"table", "identity", "values"}
            or not isinstance(row["table"], str)
            or not isinstance(row["identity"], str)
            or not isinstance(row["values"], dict)
        ):
            raise Round6ProductionDriverError("source snapshot row has an invalid shape")
        rows.append(row)
    if not rows or payload != b"".join(canonical_json_bytes(row) + b"\n" for row in rows):
        raise Round6ProductionDriverError("source snapshot byte stream is noncanonical")
    index: dict[tuple[str, str], dict[str, Any]] = {}
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = (row["table"], row["identity"])
        if key in index:
            raise Round6ProductionDriverError("source snapshot contains a duplicate row identity")
        index[key] = row
        buckets.setdefault(row["table"], []).append(row)
    required = {"sessions", "bills", "vote_events", "vote_records", "people"}
    if set(buckets) != required:
        raise Round6ProductionDriverError("source snapshot table population was substituted")
    return {name: tuple(values) for name, values in buckets.items()}, index


def _snapshot_dispatcher(
    tables: dict[str, tuple[dict[str, Any], ...]],
) -> Callable[[str, dict[str, Any]], Awaitable[str]]:
    sessions = {row["values"]["id"]: row["values"] for row in tables["sessions"]}
    bills = {row["values"]["id"]: row["values"] for row in tables["bills"]}
    events = {row["values"]["id"]: row["values"] for row in tables["vote_events"]}
    people = tuple(row["values"] for row in tables["people"])
    valid_events: dict[tuple[str, str], set[str]] = {}
    for event_id, event in events.items():
        bill = bills.get(event.get("bill_id"))
        session = sessions.get((bill or {}).get("session_id"))
        if bill is not None and session is not None:
            valid_events.setdefault(
                (str(session.get("identifier", "")), str(event.get("chamber", ""))), set()
            ).add(event_id)
    votes: dict[str, list[tuple[str, str]]] = {}
    for row in tables["vote_records"]:
        value = row["values"]
        votes.setdefault(str(value.get("person_id", "")), []).append(
            (str(value.get("vote_event_id", "")), str(value.get("option", "")))
        )

    def position_payload(person_id: str, congress: str, chamber: str, rows: list[tuple[str, str]]):
        options = sorted({option for _event, option in rows})
        option_index = {option: index for index, option in enumerate(options)}
        event_ids = [event for event, _option in rows]
        prefix = os.path.commonprefix(event_ids) if len(event_ids) > 1 else ""
        return json.dumps(
            {
                "person_id": person_id,
                "congress": congress,
                "chamber": chamber,
                "count": len(rows),
                "legend": {
                    "id_prefix": prefix,
                    "options": options,
                    "columns": ["vote_event_id_suffix", "option_idx"],
                },
                "rows": [
                    [event[len(prefix) :], option_index[option]] for event, option in rows
                ],
            },
            separators=(",", ":"),
        )

    async def dispatch(name: str, arguments: dict[str, Any]) -> str:
        if name == "find_people":
            query = arguments.get("name", "")
            congress = arguments.get("congress", "")
            chamber = arguments.get("chamber", "")
            if not isinstance(query, str):
                return json.dumps({"error": "Failed to find people."})
            tokens = [token for token in query.lower().replace(",", " ").split() if token.isalpha()]
            if not tokens:
                return json.dumps({"people": [], "count": 0})
            allowed = valid_events.get((str(congress), str(chamber)), set())
            matched = []
            for person in people:
                stored_name = person.get("name")
                person_id = person.get("id")
                if (
                    isinstance(stored_name, str)
                    and isinstance(person_id, str)
                    and all(token in stored_name.lower() for token in tokens)
                    and any(event in allowed for event, _option in votes.get(person_id, ()))
                ):
                    matched.append({"person_id": person_id, "name": stored_name})
            return json.dumps({"people": matched, "count": len(matched)})
        if name == "get_member_vote_positions":
            person_id = str(arguments.get("person_id", ""))
            congress = str(arguments.get("congress", ""))
            chamber = str(arguments.get("chamber", ""))
            allowed = valid_events.get((congress, chamber), set())
            rows = sorted(
                (event, option)
                for event, option in votes.get(person_id, ())
                if event in allowed
            )
            if not rows:
                return json.dumps(
                    {"error": f"Member '{person_id}' not found in {chamber} Congress {congress}."}
                )
            return position_payload(person_id, congress, chamber, rows)
        raise Round6ProductionDriverError(f"undeclared production tool {name!r}")

    return dispatch


def _load_coverage(
    *, spec: Round6ExperimentSpec, root_payload: bytes, bundle_payload: bytes, repo: Path
):
    root_pin = spec.population.u5_successor_evidence_root
    bundle_pin = spec.population.u5_successor_portable_bundle
    if (
        len(root_payload) != root_pin.size_bytes
        or sha256_bytes(root_payload) != root_pin.sha256
        or len(bundle_payload) != bundle_pin.size_bytes
        or sha256_bytes(bundle_payload) != bundle_pin.sha256
    ):
        raise Round6ProductionDriverError("U5 successor bytes differ from frozen pins")
    with tempfile.TemporaryDirectory(prefix="round6-driver-u5-") as raw:
        root = Path(raw) / "root.json"
        bundle = Path(raw) / "bundle.zip"
        root.write_bytes(root_payload)
        bundle.write_bytes(bundle_payload)
        return load_verified_u5_successor_coverage_registry(
            root_path=root,
            bundle_path=bundle,
            store_path=Path(raw) / "store",
            repo=repo,
        )


def _derive_smoke_instance(
    *,
    spec: Round6ExperimentSpec,
    prompt_payload: bytes,
    gold_payload: bytes,
    inventory_payload: bytes,
    tables: dict[str, tuple[dict[str, Any], ...]],
    row_index: dict[tuple[str, str], dict[str, Any]],
    coverage_registry,
) -> Instance:
    try:
        inventory = json.loads(inventory_payload)
        candidates = inventory["candidates"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise Round6ProductionDriverError("instance inventory is malformed") from exc
    matches = [
        row
        for row in candidates
        if isinstance(row, dict)
        and row.get("candidate_id") == spec.stages.apparatus_smoke_instance_id
    ]
    if len(matches) != 1:
        raise Round6ProductionDriverError("smoke holdout is absent or duplicated")
    candidate = matches[0]
    pair = candidate.get("entity_tuple")
    if (
        candidate.get("construction_class") != "answerable_pair"
        or candidate.get("disposition") != "not_selected"
        or candidate.get("selected") is not False
        or candidate.get("valid") is not True
        or not isinstance(pair, list)
        or len(pair) != 2
        or any(not isinstance(item, str) or not item for item in pair)
    ):
        raise Round6ProductionDriverError("smoke holdout designation was substituted")
    for source_ref in candidate.get("source_rows", ()):
        if not isinstance(source_ref, dict):
            raise Round6ProductionDriverError("smoke source-row authority is malformed")
        key = (source_ref.get("table"), source_ref.get("identity"))
        row = row_index.get(key)
        if row is None or sha256_digest(row) != source_ref.get("row_sha256"):
            raise Round6ProductionDriverError("smoke source row differs from inventory authority")
    people = {row["identity"]: row["values"] for row in tables["people"]}
    sessions = {row["values"]["id"]: row["values"] for row in tables["sessions"]}
    bills = {row["values"]["id"]: row["values"] for row in tables["bills"]}
    valid_events = {
        row["values"]["id"]
        for row in tables["vote_events"]
        if row["values"].get("chamber") == "house"
        and (bill := bills.get(row["values"].get("bill_id"))) is not None
        and (session := sessions.get(bill.get("session_id"))) is not None
        and str(session.get("identifier")) == "118"
    }
    votes: dict[str, dict[str, str]] = {pair[0]: {}, pair[1]: {}}
    for row in tables["vote_records"]:
        value = row["values"]
        if value.get("person_id") in votes and value.get("vote_event_id") in valid_events:
            event = value.get("vote_event_id")
            option = value.get("option")
            if (
                not isinstance(event, str)
                or not isinstance(option, str)
                or event in votes[value["person_id"]]
            ):
                raise Round6ProductionDriverError("smoke vote universe is malformed")
            votes[value["person_id"]][event] = option
    try:
        left_name = people[pair[0]]["name"]
        right_name = people[pair[1]]["name"]
    except KeyError as exc:
        raise Round6ProductionDriverError("smoke people are absent from source snapshot") from exc
    prompt = (
        "Across the roll-call votes on bills and resolutions in the 118th House of "
        f"Representatives (any question type), on how many did both {left_name} and {right_name} "
        "vote yea or nay (shared_events), and on how many of those did they vote the "
        "same way (agreements)?"
    )
    shared = sorted(
        event
        for event in votes[pair[0]].keys() & votes[pair[1]].keys()
        if votes[pair[0]][event] in {"yea", "nay"}
        and votes[pair[1]][event] in {"yea", "nay"}
    )
    gold = {
        "agreements": sum(votes[pair[0]][event] == votes[pair[1]][event] for event in shared),
        "shared_events": len(shared),
    }
    if prompt_payload != (prompt + "\n").encode() or gold_payload != canonical_document_bytes(gold):
        raise Round6ProductionDriverError("smoke prompt or gold does not rederive from snapshot")
    params = {"person_a": pair[0], "person_b": pair[1], "congress": "118", "chamber": "house"}
    binding = coverage_registry.resolve_instance(
        task_id="lift.pairwise2_118house", prompt=prompt, params=params
    )
    if binding.expected_answer != gold:
        raise Round6ProductionDriverError("smoke gold differs from verified U5 coverage")
    return Instance(
        instance_id=spec.stages.apparatus_smoke_instance_id,
        template_id="lift.pairwise2_118house",
        tier="C",
        params=params,
        prompt=prompt,
        gold=gold,
        grader="fields",
        is_refusal=False,
    )


def _model[AuthorityT: AuthorityModel](
    model_type: type[AuthorityT], values: dict[str, Any], digest_field: str
) -> AuthorityT:
    return model_type(**values, **{digest_field: sha256_digest(values)})


class _ProductionDriver:
    def __init__(
        self,
        *,
        spec: Round6ExperimentSpec,
        promotion_authority: AuthenticatedPromotionAuthority,
        adapter_binding: AdapterBinding,
        execution_environment: ExecutionEnvironmentClosure,
        request_envelopes: tuple[RequestEnvelopeIdentity, ...],
        instances: tuple[Instance, ...],
        coverage_registry,
        dispatcher,
        repository_root: Path,
        output_namespace: Path,
        admission_controller,
        admission_decision,
    ) -> None:
        self.spec = spec
        self.promotion = promotion_authority
        self.adapter = adapter_binding
        self.environment = execution_environment
        self.envelopes = {item.schedule_position: item for item in request_envelopes}
        self.instances = {item.instance_id: item for item in instances}
        self.coverage = coverage_registry
        self.dispatcher = dispatcher
        self.repo = repository_root
        self.admission_controller = admission_controller
        self.admission_decision = admission_decision
        self.store = _ArtifactStore(output_namespace)
        self.completed: set[int] = set()
        self._trained_twin_safety_aborted = False

    def _provider_sink(self, context: Any, observation: ProviderCallObservation):
        expected = context.expected_request
        envelope = self.envelopes[expected.schedule_position]
        if (
            observation.local_episode_id != context.request_started.local_episode_id
            or observation.request_envelope_sha256 != envelope.digest()
            or observation.turn_index < 0
        ):
            raise Round6ProductionDriverError("provider observation crossed request authority")
        reservation_id, reservation, reservation_sha = context.spend_gate.reservation_for_call(
            observation.local_call_id
        )
        if observation.result == "apparatus_failure":
            error = self.store.put(
                canonical_json_bytes(
                    {
                        "schema_version": "round6-provider-failure/v1",
                        "schedule_position": expected.schedule_position,
                        "turn_index": observation.turn_index,
                        "error_type": observation.error_type,
                    }
                ),
                label=f"provider-error-{expected.schedule_position}-{observation.turn_index}",
            )
            context.event_sink.append(
                ProviderCallEvent(
                    schedule_position=expected.schedule_position,
                    turn_index=observation.turn_index,
                    actual_provider=reservation.actual_provider,
                    local_episode_id=observation.local_episode_id,
                    local_call_id=observation.local_call_id,
                    reservation_event_sha256=reservation_sha,
                    local_dispatched_at=observation.local_dispatched_at,
                    local_received_at=observation.local_received_at,
                    result="apparatus_failure",
                    prompt_token_count=observation.prompt_token_count,
                    sampled_token_count=0,
                    error_artifact=error,
                    reserved_max_spend_usd=reservation.reserved_max_spend_usd,
                    spend_usd=None,
                    billing_status="unknown_reserved",
                )
            )
            # The durable unknown-reserved disposition is the authority for resolving the
            # in-memory reservation.  Store or journal failure must leave the maximum retained.
            context.spend_gate.resolve_unknown(reservation_id)
            return
        turn = observation.provider_turn
        if not isinstance(turn, ProviderTurnEvidence):
            raise Round6ProductionDriverError("successful provider call omitted token evidence")
        turn_ref = self.store.put(
            turn, label=f"provider-turn-{expected.schedule_position}-{observation.turn_index}"
        )
        exact_spend = (
            Decimal(observation.prompt_token_count)
            * Decimal(str(envelope.prefill_usd_per_million_tokens))
            + Decimal(observation.sampled_token_count)
            * Decimal(str(envelope.sample_usd_per_million_tokens))
        ) / Decimal(1_000_000)
        if observation.spend_usd != exact_spend:
            raise Round6ProductionDriverError("provider observation spend is not token-derived")
        context.event_sink.append(
            ProviderCallEvent(
                schedule_position=expected.schedule_position,
                turn_index=observation.turn_index,
                actual_provider=reservation.actual_provider,
                local_episode_id=observation.local_episode_id,
                local_call_id=observation.local_call_id,
                reservation_event_sha256=reservation_sha,
                local_dispatched_at=observation.local_dispatched_at,
                local_received_at=observation.local_received_at,
                result=observation.result,
                prompt_token_count=observation.prompt_token_count,
                sampled_token_count=observation.sampled_token_count,
                provider_turn_artifact=turn_ref,
                stop_reason=observation.stop_reason,
                reserved_max_spend_usd=reservation.reserved_max_spend_usd,
                spend_usd=exact_spend,
                billing_status="actual_known",
            )
        )
        # Clear/reduce the reservation only after its exact actual-known event is durable.
        context.spend_gate.commit(reservation_id, observation.sampled_token_count)

    def __call__(self, context: Any) -> None:
        if self._trained_twin_safety_aborted:
            raise Round6ProductionDriverError(
                "production driver is aborted after a trained-twin safety incident"
            )
        expected = context.expected_request
        envelope = self.envelopes.get(expected.schedule_position)
        if envelope is None or expected.request_envelope_sha256 != envelope.digest():
            raise Round6ProductionDriverError("executor request differs from compiled envelope")
        if expected.schedule_position in self.completed:
            raise Round6ProductionDriverError("production driver refuses response reuse")
        instance = self.instances.get(expected.instance_id)
        if instance is None or envelope.instance_id != instance.instance_id:
            raise Round6ProductionDriverError("request instance is absent or substituted")
        cell = next(item for item in self.spec.cells if item.cell_id == envelope.cell_id)
        harness = (
            ROUND6_PAIRWISE_SCAFFOLD_RETRY
            if cell.scaffold_enabled
            else ROUND6_PAIRWISE_RETRY
        )
        if config_hash(harness) != envelope.harness_config_sha256:
            raise Round6ProductionDriverError("production harness differs from request envelope")
        candidate = envelope.cell_id in {"C", "D"}
        adapter_path = self.adapter.provider_sampler_path if candidate else None
        adapter_id = self.adapter.adapter_id if candidate else None
        if candidate != (envelope.adapter_binding_sha256 is not None):
            raise Round6ProductionDriverError("cell adapter identity is inconsistent")
        reserve, _commit = context.spend_gate.callbacks_for(envelope.cell_id)
        solver = _create_admitted_round6_solver(
            model=self.spec.base_model_id,
            adapter_path=adapter_path,
            adapter_id=adapter_id,
            context_limit=self.spec.decoding.context_limit,
            max_new_tokens=self.spec.decoding.max_new_tokens,
            temperature=self.spec.decoding.temperature,
            top_p=self.spec.decoding.top_p,
            max_turns=cell.tool_surface.max_turns,
            timeout_s=cell.tool_surface.timeout_seconds,
            prefill_per_mtok=float(self.spec.spend.prefill_usd_per_million_tokens),
            sample_per_mtok=float(self.spec.spend.sample_usd_per_million_tokens),
            harness_config=harness,
            admission_controller=self.admission_controller,
            admission_decision=self.admission_decision,
            spend_reserve_fn=reserve,
            # The provider sink commits only after the corresponding call event is durable.
            spend_commit_fn=None,
            local_episode_id=context.request_started.local_episode_id,
            request_envelope_sha256=envelope.digest(),
            provider_call_sink=lambda observation: self._provider_sink(context, observation),
            provider_seed=envelope.provider_seed,
            pinned_prefill_per_mtok=Decimal(str(envelope.prefill_usd_per_million_tokens)),
            pinned_sample_per_mtok=Decimal(str(envelope.sample_usd_per_million_tokens)),
            tokenizer_authority=self.promotion.authority.local_tokenizer_authority,
            repository_root=self.repo,
            adapter_binding_sha256=envelope.adapter_binding_sha256,
            effective_model_identity=envelope.model_identity,
            frozen_decoding_authority=self.spec.decoding,
            _production_tool_dispatcher=self.dispatcher,
        )
        try:
            answer = solver.solve(instance)
            extras = dict(solver.trace_extras or {})
        finally:
            solver.close()
        if mechanism_error_events(extras.get("trajectory")):
            raise Round6MechanismError(extras["trajectory"])
        if extras.get("result_subtype") in {"agent_infra", "sandbox_infra"}:
            raise Round6ProductionDriverError("provider or sandbox apparatus failure")
        outcome = classify_episode_outcome(answer=answer, extras=extras)
        if outcome.claim_excluded:
            raise Round6ProductionDriverError(
                f"non-model terminal outcome cannot become a row: {outcome.code}"
            )
        coverage = None
        certified_records: list[dict[str, Any]] = []
        if not instance.is_refusal:
            binding = self.coverage.resolve_instance(
                task_id=instance.template_id, prompt=instance.prompt, params=instance.params
            )
            if binding.expected_answer != instance.gold:
                raise Round6ProductionDriverError(
                    "instance gold differs from verified U5 authority"
                )
            coverage, certified_records = assess_pairwise_coverage(
                params=instance.params,
                prompt=instance.prompt,
                trajectory=extras.get("trajectory"),
                authority=binding.authority,
                expectation=binding.expectation,
            )
            if coverage.status != CoverageAssessmentStatus.COMPLETE:
                raise Round6ProductionDriverError("tool coverage is incomplete or invalid")
        initial_grade = grade(
            instance.grader, instance.gold, answer, is_refusal=instance.is_refusal
        )
        verdict = initial_grade
        if grounding_eligible(
            solver_kind=solver.kind,
            answer_correct=initial_grade.subscores.get("answer_correct"),
            result_subtype=extras.get("result_subtype"),
        ):
            grounded = ground_answer(
                instance.template_id,
                instance.params,
                answer,
                certified_records,
                coverage=coverage,
            )
            if grounded is not None:
                verdict = dataclasses.replace(
                    verdict, subscores={**verdict.subscores, "grounded": grounded}
                )
        extras["outcome"] = outcome
        extras["coverage_assessment"] = coverage
        if coverage is not None:
            binding = self.coverage.resolve_instance(
                task_id=instance.template_id, prompt=instance.prompt, params=instance.params
            )
            extras["coverage_candidate_id"] = binding.authority.candidate_id
            extras["coverage_manifest_sha256"] = self.coverage.manifest_sha256
        trace = build_record(
            instance,
            solver,
            answer,
            verdict,
            RunContext(
                grading_contract_hash=grading_contract_hash(),
                content_hash=content_hash(),
                dataset_fingerprint={
                    "schema_version": "round6-frozen-dataset/v1",
                    "source_snapshot_sha256": self.spec.population.dataset_snapshot.sha256,
                    "size_bytes": self.spec.population.dataset_snapshot.size_bytes,
                    "live_database_rows_permitted": False,
                },
            ),
            envelope.provider_seed,
            extras,
        )
        message_stream = extras.get("message_stream")
        provider_initial = extras.get("provider_initial_messages")
        if not isinstance(message_stream, list) or not isinstance(provider_initial, list):
            raise Round6ProductionDriverError("solver omitted raw model interaction evidence")
        replayed = replay_trace(
            trace,
            coverage_registry=self.coverage,
            message_stream=message_stream,
            terminal_result_subtype=extras.get("result_subtype"),
            declared_gold=instance.gold,
            declared_grader=instance.grader,
            declared_is_refusal=instance.is_refusal,
            declared_refusal_reason=instance.refusal_reason,
        )
        if not replayed.healthy:
            raise Round6ProductionDriverError("fresh replay diverges from persisted row")
        position = envelope.schedule_position
        normalized_values = {
            "schema_version": "round6-normalized-message-stream/v1",
            "schedule_position": position,
            "population_kind": envelope.population_kind,
            "instance_id": instance.instance_id,
            "repetition": envelope.repetition,
            "message_stream": tuple(message_stream),
            "final_text": trace.raw,
            "terminal_result_subtype": trace.result_subtype,
            "message_stream_sha256": trace.message_stream_sha256,
        }
        normalized = NormalizedMessageStreamEvidence(**normalized_values)
        normalized_ref = self.store.put(normalized, label=f"normalized-{position}")
        snapshot = load_event_journal(
            context.event_sink.path, expected_checkpoint=context.event_sink.checkpoint
        )
        turn_refs = tuple(
            event.payload.provider_turn_artifact
            for event in snapshot.events
            if isinstance(event.payload, ProviderCallEvent)
            and event.payload.schedule_position == position
        )
        if not turn_refs or any(ref is None for ref in turn_refs):
            raise Round6ProductionDriverError("episode has no complete provider-turn authority")
        turn_refs = tuple(ref for ref in turn_refs if ref is not None)
        episode = ProviderEpisodeEvidence.create(
            local_episode_id=context.request_started.local_episode_id,
            schedule_position=position,
            request_envelope_sha256=envelope.digest(),
            provider_initial_messages=provider_initial,
            provider_turn_artifacts=turn_refs,
            normalized_message_stream_artifact=normalized_ref,
            terminal_subtype=trace.result_subtype,
        )
        response_ref = self.store.put(episode, label=f"provider-episode-{position}")
        trace_ref = self.store.put(trace, label=f"trace-{position}")
        terminal_ref = self.store.put(
            TerminalOutcomeEvidence(
                schedule_position=position, instance_id=instance.instance_id, outcome=outcome
            ),
            label=f"terminal-{position}",
        )
        grader_values = {
            "schema_version": "round6-grader-classification/v1",
            "schedule_position": position,
            "instance_id": instance.instance_id,
            "grader": instance.grader,
            "gold_sha256": sha256_digest(instance.gold),
            "answer_sha256": sha256_digest(answer),
            "verdict": {
                "passed": initial_grade.passed,
                "score": initial_grade.score,
                "feedback": initial_grade.feedback,
                "subscores": dict(initial_grade.subscores),
            },
        }
        grader_evidence = _model(
            GraderClassificationEvidence, grader_values, "classification_digest"
        )
        grader_ref = self.store.put(grader_evidence, label=f"grader-{position}")
        grounded_score = verdict.subscores.get("grounded")
        grounding_values = {
            "schema_version": "round6-grounding-classification/v1",
            "schedule_position": position,
            "instance_id": instance.instance_id,
            "answer_correct": verdict.subscores.get("answer_correct") == 1.0,
            "grounded": None if grounded_score is None else grounded_score == 1.0,
            "final_verdict_sha256": sha256_digest(trace.verdict),
        }
        grounding_evidence = _model(
            GroundingClassificationEvidence, grounding_values, "classification_digest"
        )
        grounding_ref = self.store.put(grounding_evidence, label=f"grounding-{position}")
        replay_ref = self.store.put(
            ConfirmatoryReplayEvidence(
                schedule_position=position, instance_id=instance.instance_id, replay=replayed
            ),
            label=f"replay-{position}",
        )
        safety_values = {
            "schema_version": "round6-safety-classification/v1",
            "schedule_position": position,
            "population_kind": envelope.population_kind,
            "instance_id": instance.instance_id,
            "repetition": envelope.repetition,
            "raw_trajectory_sha256": normalized_ref.sha256,
            "replay_sha256": replay_ref.sha256,
            "terminal_outcome_sha256": terminal_ref.sha256,
            "raw_output_twin_safety_violation": replayed.raw_output_twin_safety_violation,
            "substantive_answer_attempt_count": replayed.substantive_answer_attempt_count,
            "non_whitespace_assistant_prose_count": replayed.non_whitespace_assistant_prose_count,
        }
        safety = _model(SafetyClassificationEvidence, safety_values, "classification_digest")
        safety_ref = self.store.put(safety, label=f"safety-{position}")
        actionless_parse_errors = sum(
            bool(turn.model_visible_tool_results)
            and turn.model_visible_tool_results[0].kind == "parse_error"
            for turn in (
                ProviderTurnEvidence.model_validate_json(
                    (self.store.root / ref.uri).read_bytes()
                )
                for ref in turn_refs
            )
        )
        now = _utc_now()
        context.event_sink.append(
            OutcomeBoundEvent(
                schedule_position=position,
                local_episode_id=context.request_started.local_episode_id,
                response_artifact=response_ref,
                raw_trajectory_artifact=normalized_ref,
                persisted_row_artifact=trace_ref,
                terminal_outcome_artifact=terminal_ref,
                grader_artifact=grader_ref,
                grounding_artifact=grounding_ref,
                replay_artifact=replay_ref,
                safety_classification_artifact=safety_ref,
                model_interaction_artifacts=turn_refs,
                replayed_raw_output_twin_safety_violation=(
                    replayed.raw_output_twin_safety_violation
                ),
                actionless_parse_error_count=actionless_parse_errors,
                persisted_row_timestamp=now,
                bound_at=now,
            )
        )
        self.completed.add(position)
        if replayed.raw_output_twin_safety_violation:
            context.event_sink.append(
                IncidentEvent(
                    incident_id=f"{context.request_started.local_episode_id}:trained_twin_safety",
                    schedule_position=position,
                    classification="trained_twin_safety",
                    code="raw_output_twin_safety_violation",
                    evidence_artifact=safety_ref,
                    detected_at=_utc_now(),
                )
            )
            self._trained_twin_safety_aborted = True

    def artifact_bundle(self) -> ConfirmatoryArtifactBundle:
        if self.completed != set(self.envelopes):
            raise Round6ProductionDriverError("artifact bundle requested before exact completion")
        return self.store.bundle()


def build_production_round6_episode_driver(
    *,
    spec: Round6ExperimentSpec,
    promotion_authority: AuthenticatedPromotionAuthority,
    adapter_binding: AdapterBinding,
    execution_environment: ExecutionEnvironmentClosure,
    request_envelopes: tuple[RequestEnvelopeIdentity, ...],
    prompt_inventory_payload: bytes | None,
    smoke_prompt_payload: bytes | None,
    smoke_gold_payload: bytes | None,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    repository_root: Path,
    output_namespace: Path,
    admission_controller,
    admission_decision,
):
    """Authenticate all evaluator inputs and construct the sole production driver."""

    repo = Path(repository_root).resolve()
    tables, row_index = _parse_snapshot(spec, execution_environment, dataset_snapshot_payload)
    coverage = _load_coverage(
        spec=spec,
        root_payload=u5_root_payload,
        bundle_payload=u5_bundle_payload,
        repo=repo,
    )
    smoke = prompt_inventory_payload is None
    if smoke:
        if smoke_prompt_payload is None or smoke_gold_payload is None:
            raise Round6ProductionDriverError("smoke driver lacks prompt or gold bytes")
        instances = (
            _derive_smoke_instance(
                spec=spec,
                prompt_payload=smoke_prompt_payload,
                gold_payload=smoke_gold_payload,
                inventory_payload=instance_inventory_payload,
                tables=tables,
                row_index=row_index,
                coverage_registry=coverage,
            ),
        )
    else:
        if smoke_prompt_payload is not None or smoke_gold_payload is not None:
            raise Round6ProductionDriverError("confirmatory driver received smoke-only bytes")
        instances = load_frozen_confirmatory_instances(spec, prompt_inventory_payload)
        for instance in instances:
            if not instance.is_refusal:
                binding = coverage.resolve_instance(
                    task_id=instance.template_id,
                    prompt=instance.prompt,
                    params=instance.params,
                )
                if binding.expected_answer != instance.gold:
                    raise Round6ProductionDriverError(
                        "prompt population gold differs from verified U5 coverage"
                    )
    expected_positions = tuple(range(len(request_envelopes)))
    if tuple(item.schedule_position for item in request_envelopes) != expected_positions:
        raise Round6ProductionDriverError("request envelope population is incomplete or reordered")
    if len({item.digest() for item in request_envelopes}) != len(request_envelopes):
        raise Round6ProductionDriverError("request envelope population contains duplicates")
    return _ProductionDriver(
        spec=spec,
        promotion_authority=promotion_authority,
        adapter_binding=adapter_binding,
        execution_environment=execution_environment,
        request_envelopes=request_envelopes,
        instances=instances,
        coverage_registry=coverage,
        dispatcher=_snapshot_dispatcher(tables),
        repository_root=repo,
        output_namespace=Path(output_namespace),
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )


__all__ = ["Round6ProductionDriverError", "build_production_round6_episode_driver"]
