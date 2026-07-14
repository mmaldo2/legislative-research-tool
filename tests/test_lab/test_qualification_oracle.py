from __future__ import annotations

import ast
import copy
import hashlib
import inspect
import json

import pytest

import lab.qualification.oracle as oracle_module
from lab.qualification.oracle import (
    LabPublicExecutor,
    OracleInputError,
    build_oracle_input,
    run_pairwise_oracle,
)
from lab.solvers import research_tool_for, submit_tool_for

TEMPLATE_LIFT_PAIRWISE2 = "lift.pairwise2_118house"

PROMPT = (
    "Across the roll-call votes on bills and resolutions in the 118th House of "
    "Representatives (any question type), on how many did both Rep. Alpha, Alice [D-AA-1] "
    "and Rep. Beta, Bob [R-BB-2] vote yea or nay (shared_events), and on how many of those "
    "did they vote the same way (agreements)?"
)
AMBIGUOUS_PROMPT = (
    "Across the roll-call votes on bills and resolutions in the 118th House of "
    "Representatives (any question type), on how many did both Rep. Smith and Rep. Jones vote "
    "yea or nay (shared_events), and on how many of those did they vote the same way "
    "(agreements)?"
)


def _schemas() -> list[dict]:
    return [
        copy.deepcopy(research_tool_for("find_people")),
        copy.deepcopy(research_tool_for("get_member_vote_positions")),
        copy.deepcopy(submit_tool_for(TEMPLATE_LIFT_PAIRWISE2)),
    ]


def _budget(**updates: int) -> dict[str, int]:
    value = {
        "max_tool_calls": 5,
        "max_turns": 20,
        "max_observation_bytes": 32_000,
        "max_total_observation_bytes": 64_000,
        "max_submission_bytes": 1_000,
        "context_window_tokens": 65_536,
        "usable_context_tokens": 58_982,
        "timeout_s": 600,
        "max_budget_microusd": 3_500_000,
    }
    value.update(updates)
    return value


def _positions(person_id: str, votes: list[tuple[str, str]], **extra) -> str:
    options = sorted({option for _, option in votes})
    index = {option: i for i, option in enumerate(options)}
    payload = {
        "person_id": person_id,
        "congress": "118",
        "chamber": "house",
        "count": len(votes),
        "legend": {
            "id_prefix": "event-",
            "options": options,
            "columns": ["vote_event_id_suffix", "option_idx"],
        },
        "rows": [[event.removeprefix("event-"), index[option]] for event, option in votes],
        **extra,
    }
    return json.dumps(payload, separators=(",", ":"))


class FakePublicExecutor:
    def __init__(self, *, ambiguous: bool = False, unavailable: bool = False):
        self.calls: list[tuple[str, dict]] = []
        self.persisted_answer = None
        self.ambiguous = ambiguous
        self.unavailable = unavailable
        self.position_overrides: dict[str, object] = {}
        self.ack = json.dumps({"status": "recorded"})
        self.persistence_override = None

    async def execute(self, tool_name: str, arguments: dict) -> object:
        self.calls.append((tool_name, copy.deepcopy(arguments)))
        if tool_name == "find_people":
            query = arguments["name"]
            if self.unavailable:
                return json.dumps({"people": [], "count": 0})
            if self.ambiguous:
                return json.dumps(
                    {
                        "people": [
                            {"person_id": f"{query}-1", "name": f"Rep. {query}, One"},
                            {"person_id": f"{query}-2", "name": f"Rep. {query}, Two"},
                        ],
                        "count": 2,
                    }
                )
            person_id = "A001" if "Alpha" in query else "B002"
            return json.dumps(
                {"people": [{"person_id": person_id, "name": f"Rep. {query}"}], "count": 1}
            )
        if tool_name == "get_member_vote_positions":
            pid = arguments["person_id"]
            if pid in self.position_overrides:
                return self.position_overrides[pid]
            votes = {
                "A001": [
                    ("event-1", "yea"),
                    ("event-2", "nay"),
                    ("event-3", "present"),
                    ("event-4", "yea"),
                ],
                "B002": [
                    ("event-1", "yea"),
                    ("event-2", "yea"),
                    ("event-3", "nay"),
                    ("event-5", "nay"),
                ],
            }[pid]
            return _positions(pid, votes)
        if tool_name == "submit_answer":
            self.persisted_answer = (
                copy.deepcopy(self.persistence_override)
                if self.persistence_override is not None
                else (
                    "not_in_the_data"
                    if arguments.get("refused") is True
                    else {
                        "agreements": arguments["agreements"],
                        "shared_events": arguments["shared_events"],
                    }
                )
            )
            return self.ack
        raise AssertionError(f"unexpected tool {tool_name}")


def _input(prompt: str = PROMPT, **budget_updates: int) -> bytes:
    return build_oracle_input(prompt, _schemas(), _budget(**budget_updates))


@pytest.mark.asyncio
async def test_answerable_held_out_prompt_uses_public_surface_and_computes_independently():
    executor = FakePublicExecutor()

    result = await run_pairwise_oracle(_input(), executor)

    assert result.outcome == "answered"
    assert result.answer == {"agreements": 1, "shared_events": 2}
    assert [name for name, _ in executor.calls] == [
        "find_people",
        "find_people",
        "get_member_vote_positions",
        "get_member_vote_positions",
        "submit_answer",
    ]
    assert executor.calls[0][1] == {"name": "Alpha, Alice", "congress": "118", "chamber": "house"}
    assert executor.calls[1][1] == {"name": "Beta, Bob", "congress": "118", "chamber": "house"}
    assert result.trace["calculation"] == {
        "agreements": 1,
        "eligible_options": ["nay", "yea"],
        "shared_events": 2,
    }
    assert result.trace["public_input"]["budget"] == _budget()
    assert result.trace["completeness"][0]["declared_count"] == 4
    assert result.trace_digest == result.recompute_digest()
    assert result.trace_bytes == result.recompute_bytes()
    for call in result.trace["calls"]:
        raw = call["observation_raw_text"]
        assert json.loads(raw) == call["observation"]
        assert hashlib.sha256(raw.encode("utf-8")).hexdigest() == call["observation_digest"]
    assert result.trace["calls"][-1]["observation_raw_text"] == executor.ack
    serialized = result.trace_bytes.decode("ascii")
    assert "gold" not in serialized
    assert "params" not in serialized
    assert "candidate_id" not in serialized


@pytest.mark.asyncio
async def test_second_held_out_pair_defeats_item_lookup_behavior():
    prompt = PROMPT.replace("Alpha, Alice", "Gamma, Gina").replace("Beta, Bob", "Delta, Dan")
    executor = FakePublicExecutor()
    # Resolution is prompt-driven; arbitrary unseen display names still traverse both public tools.
    result = await run_pairwise_oracle(_input(prompt), executor)
    assert result.outcome == "answered"
    assert executor.calls[0][1]["name"] == "Gamma, Gina"
    assert executor.calls[1][1]["name"] == "Delta, Dan"


@pytest.mark.asyncio
async def test_non_representative_house_titles_from_frozen_population_parse_public_names():
    prompt = PROMPT.replace("Rep. Alpha, Alice", "Del. Alpha, Alice").replace(
        "Rep. Beta, Bob", "Rescom. Beta, Bob"
    )
    executor = FakePublicExecutor()
    result = await run_pairwise_oracle(_input(prompt), executor)
    assert result.outcome == "answered"
    assert executor.calls[0][1]["name"] == "Alpha, Alice"
    assert executor.calls[1][1]["name"] == "Beta, Bob"


@pytest.mark.asyncio
async def test_ambiguity_refuses_through_submission_seam():
    executor = FakePublicExecutor(ambiguous=True)
    result = await run_pairwise_oracle(_input(AMBIGUOUS_PROMPT), executor)
    assert result.outcome == "refused"
    assert result.refusal_reason == "person_ambiguous"
    assert executor.calls[-1] == ("submit_answer", {"refused": True})
    assert result.answer == "not_in_the_data"


@pytest.mark.asyncio
async def test_unavailable_resolution_is_fail_closed_refusal_not_answer():
    executor = FakePublicExecutor(unavailable=True)
    result = await run_pairwise_oracle(_input(), executor)
    assert result.outcome == "refused"
    assert result.refusal_reason == "person_not_found"
    assert all(name != "get_member_vote_positions" for name, _ in executor.calls)


@pytest.mark.parametrize(
    "forbidden",
    ["params", "gold", "candidate_id", "canonical_ids", "split", "hidden_metadata"],
)
def test_serialized_boundary_rejects_privileged_injection(forbidden: str):
    payload = json.loads(_input())
    payload[forbidden] = {"secret": "A001"}
    with pytest.raises(OracleInputError, match="exactly"):
        run_input = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        # Validation is repeated at execution, so manually serialized bypasses also fail.
        import asyncio

        asyncio.run(run_pairwise_oracle(run_input, FakePublicExecutor()))


@pytest.mark.asyncio
async def test_oracle_never_reads_hidden_executor_objects():
    class GuardedExecutor(FakePublicExecutor):
        @property
        def params(self):
            raise AssertionError("hidden params accessed")

        @property
        def gold(self):
            raise AssertionError("hidden gold accessed")

    assert (await run_pairwise_oracle(_input(), GuardedExecutor())).outcome == "answered"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("override", "failure"),
    [
        (_positions("A001", [("event-1", "yea")], truncated=True), "truncated_observation"),
        (b"\xff", "malformed_encoding"),
        ('{"count":1,"count":2}', "malformed_observation"),
        (json.dumps({"error": "backend unavailable"}), "tool_error"),
    ],
)
async def test_malformed_truncated_or_unavailable_evidence_fails_closed(override, failure):
    executor = FakePublicExecutor()
    executor.position_overrides["A001"] = override
    result = await run_pairwise_oracle(_input(), executor)
    assert result.outcome == "failed"
    assert result.failure_code == failure
    assert all(name != "submit_answer" for name, _ in executor.calls)


@pytest.mark.asyncio
async def test_incomplete_bulk_exhaustion_fails_on_count_or_duplicate_event():
    executor = FakePublicExecutor()
    payload = json.loads(_positions("A001", [("event-1", "yea"), ("event-2", "nay")]))
    payload["count"] = 3
    executor.position_overrides["A001"] = json.dumps(payload)
    result = await run_pairwise_oracle(_input(), executor)
    assert (result.outcome, result.failure_code) == ("failed", "incomplete_evidence")

    executor = FakePublicExecutor()
    executor.position_overrides["A001"] = _positions("A001", [])
    result = await run_pairwise_oracle(_input(), executor)
    assert (result.outcome, result.failure_code) == ("failed", "incomplete_evidence")

    executor = FakePublicExecutor()
    payload = json.loads(_positions("A001", [("event-1", "yea"), ("event-2", "nay")]))
    payload["rows"][1][0] = payload["rows"][0][0]
    executor.position_overrides["A001"] = json.dumps(payload)
    result = await run_pairwise_oracle(_input(), executor)
    assert (result.outcome, result.failure_code) == ("failed", "incomplete_evidence")


@pytest.mark.asyncio
async def test_payload_and_tool_turn_budgets_fail_before_overrun():
    result = await run_pairwise_oracle(_input(max_observation_bytes=5), FakePublicExecutor())
    assert (result.outcome, result.failure_code) == ("failed", "observation_budget_exhausted")

    result = await run_pairwise_oracle(_input(max_tool_calls=4), FakePublicExecutor())
    assert (result.outcome, result.failure_code) == ("failed", "tool_budget_exhausted")

    result = await run_pairwise_oracle(_input(max_turns=4), FakePublicExecutor())
    assert (result.outcome, result.failure_code) == ("failed", "turn_budget_exhausted")

    executor = FakePublicExecutor()
    result = await run_pairwise_oracle(
        _input(usable_context_tokens=1),
        executor,
    )
    assert (result.outcome, result.failure_code) == ("failed", "context_budget_exhausted")
    assert executor.calls == []


@pytest.mark.asyncio
async def test_total_timeout_budget_fails_closed():
    import asyncio

    class SlowExecutor(FakePublicExecutor):
        async def execute(self, tool_name, arguments):
            await asyncio.sleep(2)
            return await super().execute(tool_name, arguments)

    result = await run_pairwise_oracle(_input(timeout_s=1), SlowExecutor())
    assert (result.outcome, result.failure_code) == ("failed", "timeout_exhausted")
    assert result.trace["budget_usage"]["provider_cost_microusd"] == 0


@pytest.mark.asyncio
async def test_wrong_persistence_or_acknowledgement_fails_closed():
    executor = FakePublicExecutor()
    executor.persistence_override = {"agreements": 99, "shared_events": 99}
    result = await run_pairwise_oracle(_input(), executor)
    assert (result.outcome, result.failure_code) == ("failed", "ack_persistence_mismatch")

    executor = FakePublicExecutor()
    executor.ack = json.dumps({"status": "rejected"})
    result = await run_pairwise_oracle(_input(), executor)
    assert (result.outcome, result.failure_code) == ("failed", "submission_not_acknowledged")


@pytest.mark.asyncio
async def test_schema_substitution_and_prompt_lookup_shapes_are_rejected():
    schemas = _schemas()
    schemas[0]["input_schema"]["properties"]["canonical_id"] = {"type": "string"}
    with pytest.raises(OracleInputError, match="production public schemas"):
        build_oracle_input(PROMPT, schemas, _budget())

    lookup_prompt = "pair 17"
    with pytest.raises(OracleInputError, match="pairwise2 prompt"):
        await run_pairwise_oracle(
            build_oracle_input(lookup_prompt, _schemas(), _budget()), FakePublicExecutor()
        )


@pytest.mark.asyncio
async def test_submission_payload_budget_and_malformed_record_indices_fail_closed():
    result = await run_pairwise_oracle(_input(max_submission_bytes=2), FakePublicExecutor())
    assert (result.outcome, result.failure_code) == ("failed", "submission_budget_exhausted")

    executor = FakePublicExecutor()
    payload = json.loads(_positions("A001", [("event-1", "yea")]))
    payload["rows"][0][1] = 100
    executor.position_overrides["A001"] = json.dumps(payload)
    result = await run_pairwise_oracle(_input(), executor)
    assert (result.outcome, result.failure_code) == ("failed", "malformed_observation")


@pytest.mark.asyncio
async def test_lab_executor_uses_real_mapper_and_persistence_invariant(monkeypatch):
    calls = []

    async def fake_lab_execute(tool_name, arguments, db, harness):
        calls.append((tool_name, arguments, db, harness))
        return json.dumps({"status": "recorded"})

    monkeypatch.setattr("lab.solvers.lab_execute_tool", fake_lab_execute)
    adapter = LabPublicExecutor(db=object(), harness=object())
    ack = await adapter.execute("submit_answer", {"agreements": 3, "shared_events": 5})
    assert json.loads(ack)["status"] == "recorded"
    assert adapter.persisted_answer == {"agreements": 3, "shared_events": 5}
    assert calls[0][0] == "submit_answer"


@pytest.mark.requires_pg
@pytest.mark.asyncio
async def test_lab_executor_traverses_real_production_handlers_and_submission_seam():
    from sqlalchemy import text

    from src.database import async_session_factory

    prompt = (
        "Across the roll-call votes on bills and resolutions in the 118th House of "
        "Representatives (any question type), on how many did both Rep. Cárdenas, Tony "
        "[D-CA-29] and Rep. Neguse, Joe [D-CO-2] vote yea or nay (shared_events), and on "
        "how many of those did they vote the same way (agreements)?"
    )
    try:
        async with async_session_factory() as db, db.begin():
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            result = await run_pairwise_oracle(
                _input(prompt), LabPublicExecutor(db=db, harness=None)
            )
    except OSError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")

    assert result.outcome == "answered"
    assert result.answer == {"agreements": 1129, "shared_events": 1163}
    assert [call["tool"] for call in result.trace["calls"]] == [
        "find_people",
        "find_people",
        "get_member_vote_positions",
        "get_member_vote_positions",
        "submit_answer",
    ]
    assert result.trace["submission"]["acknowledgement"]["status"] == "recorded"
    assert result.trace["submission"]["persistence"] == result.answer


def test_pure_oracle_module_import_closure_excludes_generators_gold_and_database_modules():
    tree = ast.parse(inspect.getsource(oracle_module))
    module_imports = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            module_imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            module_imports.append(node.module)
    forbidden = (
        "lab.experiments",
        "lab.qualification.gold",
        "lab.qualification.source_snapshot",
        "sqlalchemy",
        "src.models",
        "src.database",
    )
    assert not [name for name in module_imports if name.startswith(forbidden)]
