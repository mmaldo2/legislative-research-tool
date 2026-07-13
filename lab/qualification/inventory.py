"""Deterministic census of every lab task, schema, tool, backend, and surface."""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Mapping
from pathlib import Path

from lab import templates
from lab.execution_surfaces import EXECUTION_BACKENDS, MODEL_IDENTITIES, TOOL_SURFACES
from lab.experiments.arm_registry import ADAPTERS
from lab.experiments.lift_instances import LIFT_TEMPLATES
from lab.harness_frame import BASELINE, SCAFFOLD_PSGC_V1, canonical_dict
from lab.solvers import SUBMIT_SCHEMAS, TEMPLATE_TOOLS
from src.llm.tools import RESEARCH_TOOLS

from .canonical import sha256_digest
from .models import (
    ComponentIdentity,
    ComponentKind,
    EvidenceBinding,
    EvidenceStatus,
    ExecutionMode,
    QualificationRecord,
    QualificationState,
)
from .registry import QualificationRegistry

BACKENDS = EXECUTION_BACKENDS
SURFACES = TOOL_SURFACES


def _task_rows(
    base_registry: Mapping | None = None, lift_registry: Mapping | None = None
) -> list[tuple[str, object]]:
    base_registry = templates.TEMPLATE_REGISTRY if base_registry is None else base_registry
    lift_registry = LIFT_TEMPLATES if lift_registry is None else lift_registry
    return sorted(
        [(key, value) for key, value in base_registry.items()]
        + [(key, value) for key, value in lift_registry.items()],
        key=lambda row: row[1].template_id,
    )


def _version(descriptor: object) -> str:
    return sha256_digest(descriptor)


def _normalized_file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _implementation_digest(obj: object) -> str:
    """Bind an identity to implementation bytes, not only a mutable import name."""
    try:
        return hashlib.sha256(inspect.getsource(obj).encode("utf-8")).hexdigest()
    except (OSError, TypeError):
        module = inspect.getmodule(obj)
        if module is None or module.__file__ is None:
            raise ValueError(f"cannot locate implementation bytes for {obj!r}")
        return _normalized_file_digest(Path(module.__file__))


def _lab_file_version(
    *relative_paths: str,
    descriptor: object,
    implementation_tree: str | None = None,
) -> str:
    lab_dir = Path(__file__).resolve().parents[1]
    return _version(
        {
            "descriptor": descriptor,
            "implementation_tree": implementation_tree or _implementation_tree_digest(),
            "files": {
                path: _normalized_file_digest(lab_dir / path) for path in sorted(relative_paths)
            },
        }
    )


def _implementation_tree_digest() -> str:
    """Conservative worktree identity: any executable lab/product change moves qualification."""
    root = Path(__file__).resolve().parents[2]
    paths = sorted(
        path
        for path in (
            *root.glob("lab/**/*.py"),
            *root.glob("src/**/*.py"),
            *root.glob("migrations/**/*"),
        )
        if path.is_file()
    )
    for relative in (
        "alembic.ini",
        "docker-compose.yml",
        "pyproject.toml",
        "uv.lock",
        "lab/experiments/requirements-tinker.txt",
    ):
        path = root / relative
        if path.exists():
            paths.append(path)
    return _version(
        {
            path.relative_to(root).as_posix(): _normalized_file_digest(path)
            for path in sorted(set(paths))
        }
    )


def expected_components() -> tuple[ComponentIdentity, ...]:
    components: list[ComponentIdentity] = []
    implementation_tree = _implementation_tree_digest()
    for alias, task in _task_rows():
        descriptor = {
            "alias": alias,
            "template_id": task.template_id,
            "generator": f"{task.generate.__module__}.{task.generate.__qualname__}",
            "generator_implementation": _implementation_digest(task.generate),
            "generator_module": _normalized_file_digest(
                Path(inspect.getmodule(task.generate).__file__)
            ),
            "split_aware": bool(getattr(task, "split_aware", False)),
            "twin_design_aware": bool(getattr(task, "twin_design_aware", False)),
            "default_split": getattr(task, "default_split", None),
            "implementation_tree": implementation_tree,
        }
        components.append(
            ComponentIdentity(
                kind=ComponentKind.TASK,
                name=task.template_id,
                version=_version(descriptor),
            )
        )

    for template_id, schema in sorted(SUBMIT_SCHEMAS.items()):
        components.append(
            ComponentIdentity(
                kind=ComponentKind.SUBMISSION_SCHEMA,
                name=template_id,
                version=_lab_file_version(
                    "solvers.py",
                    "harness_frame.py",
                    implementation_tree=implementation_tree,
                    descriptor={
                        "implementation_tree": implementation_tree,
                        "schema": schema,
                        "tools": TEMPLATE_TOOLS.get(template_id),
                        "semantic_contract": "lab.solvers/v1",
                    },
                ),
            )
        )

    product_tools = {tool["name"]: tool for tool in RESEARCH_TOOLS}
    for name, definition in sorted(product_tools.items()):
        components.append(
            ComponentIdentity(
                kind=ComponentKind.TOOL,
                name=name,
                version=_lab_file_version(
                    "../src/llm/tools.py",
                    "../src/api/chat.py",
                    implementation_tree=implementation_tree,
                    descriptor={
                        "definition": definition,
                        "implementation_tree": implementation_tree,
                    },
                ),
            )
        )

    for backend in BACKENDS:
        components.append(
            ComponentIdentity(
                kind=ComponentKind.BACKEND,
                name=backend,
                version=_lab_file_version(
                    "run.py",
                    "solvers.py",
                    "openmodel_driver.py",
                    "experiments/tinker_runs.py",
                    "experiments/requirements-tinker.txt",
                    "../pyproject.toml",
                    "../uv.lock",
                    implementation_tree=implementation_tree,
                    descriptor={
                        "backend": backend,
                        "contract": "lab-backend/v1",
                        "implementation_tree": implementation_tree,
                    },
                ),
            )
        )
    for surface in SURFACES:
        components.append(
            ComponentIdentity(
                kind=ComponentKind.TOOL_SURFACE,
                name=surface,
                version=_lab_file_version(
                    "solvers.py",
                    "harness.py",
                    "harness_frame.py",
                    "harness_mechanisms.py",
                    "../src/llm/tools.py",
                    "../src/api/chat.py",
                    implementation_tree=implementation_tree,
                    descriptor={
                        "surface": surface,
                        "contract": "lab-surface/v1",
                        "implementation_tree": implementation_tree,
                    },
                ),
            )
        )

    # Authority surfaces that previously existed only as ambient module names. Each identity
    # binds the normalized implementation bytes that determine its behavior.
    components.extend(
        (
            ComponentIdentity(
                kind=ComponentKind.SOURCE,
                name="legislative-postgres",
                version=_lab_file_version(
                    "../src/database.py",
                    implementation_tree=implementation_tree,
                    descriptor={"contract": "legislative-source/v1"},
                ),
            ),
            ComponentIdentity(
                kind=ComponentKind.GOLD,
                name="trusted-sql-gold",
                version=_lab_file_version(
                    "harness.py",
                    "templates.py",
                    "experiments/lift_instances.py",
                    implementation_tree=implementation_tree,
                    descriptor={"contract": "trusted-gold/v1"},
                ),
            ),
            ComponentIdentity(
                kind=ComponentKind.EVALUATOR,
                name="submission-and-grading",
                version=_lab_file_version(
                    "graders.py",
                    "solvers.py",
                    implementation_tree=implementation_tree,
                    descriptor={"contract": "lab-evaluator/v1"},
                ),
            ),
            ComponentIdentity(
                kind=ComponentKind.GROUNDING,
                name="grounding-contract",
                version=_lab_file_version(
                    "grounding.py",
                    implementation_tree=implementation_tree,
                    descriptor={"contract": "lab-grounding/v1"},
                ),
            ),
            ComponentIdentity(
                kind=ComponentKind.ANALYZER,
                name="lift-analysis",
                version=_lab_file_version(
                    "experiments/lift_analysis.py",
                    implementation_tree=implementation_tree,
                    descriptor={"contract": "lift-analysis/v1"},
                ),
            ),
        )
    )
    for adapter_id, adapter in sorted(ADAPTERS.items()):
        components.append(
            ComponentIdentity(
                kind=ComponentKind.MODEL_ADAPTER,
                name=adapter_id,
                version=_lab_file_version(
                    "experiments/arm_registry.py",
                    implementation_tree=implementation_tree,
                    descriptor={"adapter_id": adapter_id, "record": adapter},
                ),
            )
        )
    for model_id in MODEL_IDENTITIES:
        components.append(
            ComponentIdentity(
                kind=ComponentKind.MODEL,
                name=model_id,
                version=_lab_file_version(
                    "execution_surfaces.py",
                    "ablation.py",
                    "solvers.py",
                    "openmodel_driver.py",
                    implementation_tree=implementation_tree,
                    descriptor={"model_id": model_id, "contract": "model-identity/v1"},
                ),
            )
        )
    for config in (BASELINE, SCAFFOLD_PSGC_V1):
        components.append(
            ComponentIdentity(
                kind=ComponentKind.HARNESS_CONFIG,
                name=config.config_id,
                version=_lab_file_version(
                    "harness_frame.py",
                    "harness_mechanisms.py",
                    implementation_tree=implementation_tree,
                    descriptor=canonical_dict(config),
                ),
            )
        )
    return tuple(sorted(components, key=lambda item: (item.kind.value, item.name, item.version)))


def inventory_issues(
    *,
    base_registry: Mapping | None = None,
    lift_registry: Mapping | None = None,
    submit_schemas: Mapping | None = None,
    template_tools: Mapping | None = None,
    research_tools: list[dict] | None = None,
) -> tuple[str, ...]:
    tasks = {task.template_id for _, task in _task_rows(base_registry, lift_registry)}
    schemas = set((SUBMIT_SCHEMAS if submit_schemas is None else submit_schemas).keys())
    mappings = TEMPLATE_TOOLS if template_tools is None else template_tools
    tool_mappings = set(mappings.keys())
    product_tools = {
        tool["name"] for tool in (RESEARCH_TOOLS if research_tools is None else research_tools)
    }
    issues: list[str] = []

    for template_id in sorted(tasks - schemas):
        issues.append(f"task {template_id!r} has no submission schema")
    for template_id in sorted(schemas - tasks):
        issues.append(f"orphan submission schema {template_id!r} has no registered task")
    for template_id in sorted(tasks - tool_mappings):
        issues.append(f"task {template_id!r} has no public tool mapping")
    for template_id in sorted(tool_mappings - tasks):
        issues.append(f"orphan public tool mapping {template_id!r} has no registered task")
    for template_id, names in sorted(mappings.items()):
        for name in sorted(set(names) - product_tools):
            issues.append(f"task {template_id!r} references unknown product tool {name!r}")
    return tuple(issues)


def bootstrap_draft_portfolio(
    registry: QualificationRegistry, *, actor: str, timestamp: str
) -> tuple:
    issues = inventory_issues()
    if issues:
        raise ValueError("cannot bootstrap inconsistent portfolio: " + "; ".join(issues))
    events = []
    for component in expected_components():
        policy = registry.policy_for(component)
        record = QualificationRecord(
            component=component,
            execution_mode=ExecutionMode.QUALIFICATION_ONLY,
            policy=registry.policy_ref(component),
            evidence=tuple(
                EvidenceBinding(
                    key=dimension,
                    status=EvidenceStatus.MISSING,
                    note="default-deny bootstrap; no component is grandfathered",
                )
                for dimension in policy.required_evidence
            ),
            metadata=(
                ("phase1_candidate", True),
                ("qualification_envelope", "lift.pairwise2_118house"),
            )
            if component.kind == ComponentKind.TASK and component.name == "lift.pairwise2_118house"
            else (),
        )
        current = registry.current(component)
        expected_head = current.event_hash if current else None
        events.append(
            registry.publish(
                record,
                target_state=QualificationState.DRAFT,
                actor=actor,
                reason="default-deny portfolio bootstrap",
                timestamp=timestamp,
                expected_head=expected_head,
            )
        )
    return tuple(events)
