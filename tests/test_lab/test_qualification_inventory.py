"""Proof-first contract for the default-deny qualification inventory (U1)."""

from __future__ import annotations

from copy import deepcopy

from lab.experiments.lift_instances import LIFT_TEMPLATES
from lab.qualification.inventory import (
    bootstrap_draft_portfolio,
    expected_components,
    inventory_issues,
)
from lab.qualification.models import ComponentIdentity, ComponentKind, QualificationState
from lab.qualification.registry import QualificationRegistry
from lab.solvers import SUBMIT_SCHEMAS, TEMPLATE_TOOLS
from lab.templates import TEMPLATE_REGISTRY

BASE_TASK_IDS = {template.template_id for template in TEMPLATE_REGISTRY.values()}
LIFT_TASK_IDS = {template.template_id for template in LIFT_TEMPLATES.values()}
ALL_TASK_IDS = BASE_TASK_IDS | LIFT_TASK_IDS


def _identities() -> tuple[ComponentIdentity, ...]:
    components = tuple(expected_components())
    assert components, "the portfolio inventory must never be empty"
    assert all(isinstance(item, ComponentIdentity) for item in components)
    assert len(components) == len(set(components)), "component identities must be unique"
    return components


def _names(components: tuple[ComponentIdentity, ...], kind: ComponentKind) -> set[str]:
    return {item.name for item in components if item.kind == kind}


def test_expected_components_enumerates_every_registered_task():
    components = _identities()
    task_names = _names(components, ComponentKind.TASK)

    assert len(BASE_TASK_IDS) == 12
    assert len(LIFT_TASK_IDS) == 6
    assert BASE_TASK_IDS <= task_names
    assert LIFT_TASK_IDS <= task_names
    assert task_names == ALL_TASK_IDS


def test_submission_and_tool_bindings_are_exactly_task_complete():
    assert set(SUBMIT_SCHEMAS) == ALL_TASK_IDS
    assert set(TEMPLATE_TOOLS) == ALL_TASK_IDS
    assert inventory_issues() == ()


def test_backend_and_surface_axes_are_explicit_not_fallthrough_strings():
    components = _identities()

    assert _names(components, ComponentKind.BACKEND) == {
        "messages-api",
        "agent-sdk",
        "deterministic-local",
        "tinker",
    }
    assert _names(components, ComponentKind.TOOL_SURFACE) == {"none", "ours", "web"}


def test_bootstrap_publishes_only_draft_events(tmp_path):
    registry = QualificationRegistry(tmp_path / "qualification-authority")
    components = _identities()

    bootstrap_draft_portfolio(
        registry,
        actor="qualification-inventory-test",
        timestamp="2026-07-10T00:00:00Z",
    )

    for component in components:
        event = registry.current(component)
        assert event is not None, f"bootstrap omitted {component}"
        assert event.target_state == QualificationState.DRAFT

    pairwise2 = next(
        item
        for item in components
        if item.kind == ComponentKind.TASK and item.name == "lift.pairwise2_118house"
    )
    assert registry.current(pairwise2).target_state == QualificationState.DRAFT
    pairwise_record = registry.load_record(registry.current(pairwise2).record)
    assert ("phase1_candidate", True) in pairwise_record.metadata
    assert {item.key for item in pairwise_record.evidence} == set(
        registry.policy_for(pairwise2).required_evidence
    )


def test_inventory_reports_orphan_schema_and_tool_bindings():
    schemas = deepcopy(SUBMIT_SCHEMAS)
    tools = deepcopy(TEMPLATE_TOOLS)
    schemas["orphan.schema"] = {"answer": {"type": "string"}}
    tools["orphan.toolset"] = ["get_vote_event"]

    issues = inventory_issues(submit_schemas=schemas, template_tools=tools)
    rendered = "\n".join(str(issue) for issue in issues)

    assert "orphan.schema" in rendered
    assert "orphan.toolset" in rendered
    assert "orphan" in rendered.lower()


def test_inventory_reports_missing_task_schema_and_tool_bindings():
    missing_schema = "lift.pairwise2_118house"
    missing_tools = "family1.vote_lookup"
    schemas = {key: value for key, value in SUBMIT_SCHEMAS.items() if key != missing_schema}
    tools = {key: value for key, value in TEMPLATE_TOOLS.items() if key != missing_tools}

    issues = inventory_issues(submit_schemas=schemas, template_tools=tools)
    rendered = "\n".join(str(issue) for issue in issues)

    assert missing_schema in rendered
    assert missing_tools in rendered
    assert "no submission schema" in rendered.lower()
    assert "no public tool mapping" in rendered.lower()


def test_task_version_moves_when_generator_implementation_moves(monkeypatch):
    task = next(
        template
        for template in LIFT_TEMPLATES.values()
        if template.template_id == "lift.pairwise2_118house"
    )
    before = next(
        item
        for item in expected_components()
        if item.kind == ComponentKind.TASK and item.name == task.template_id
    )
    original = task.generate

    def changed_generator(conn, n, seed, precomputed, **kwargs):
        return original(conn, n, seed, precomputed, **kwargs)

    monkeypatch.setattr(task, "generate", changed_generator)
    after = next(
        item
        for item in expected_components()
        if item.kind == ComponentKind.TASK and item.name == task.template_id
    )

    assert after.version != before.version


def test_inventory_represents_every_declared_component_kind():
    represented = {item.kind for item in expected_components()}
    assert represented == set(ComponentKind), (
        "portfolio completeness cannot omit authority kinds; "
        f"missing={sorted(kind.value for kind in set(ComponentKind) - represented)}"
    )


def test_every_component_identity_moves_with_the_implementation_tree(monkeypatch):
    import lab.qualification.inventory as inventory

    before = {(item.kind, item.name): item.version for item in expected_components()}
    monkeypatch.setattr(inventory, "_implementation_tree_digest", lambda: "f" * 64)
    after = {(item.kind, item.name): item.version for item in expected_components()}

    assert before.keys() == after.keys()
    assert all(before[key] != after[key] for key in before)


def test_expected_components_reuses_one_implementation_tree_digest(monkeypatch):
    import lab.qualification.inventory as inventory

    calls = 0

    def counted_digest():
        nonlocal calls
        calls += 1
        return "a" * 64

    monkeypatch.setattr(inventory, "_implementation_tree_digest", counted_digest)

    assert expected_components()
    assert calls == 1
